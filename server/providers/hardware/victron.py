"""
Victron VRM Provider

Fetches solar, battery, and power system data from Victron Energy's
VRM (Victron Remote Management) cloud API.

Requires:
    - VRM API Token (x-authorization header)
    - Installation ID
"""

import json
import time
import urllib.request
from datetime import datetime
from typing import Optional, Dict, List
from ..failures import say
from ..interfaces import HardwareProvider


class VictronProvider(HardwareProvider):
    """Victron VRM cloud API provider for solar/battery monitoring."""

    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "procedural",
        "why": (
            "The power system's own readings, from its maker's service."
        ),
    }
    
    def __init__(self, token: str = None, installation_id: str = None,
                 battery_instances: List[int] = None,
                 solar_instances: List[int] = None,
                 dcdc_instances: List[int] = None,
                 tank_instances: List[int] = None):
        self.token = token
        self.installation_id = installation_id
        self._base_url = "https://vrmapi.victronenergy.com/v2"
        
        # Fallback instance lists used only if VRM records don't contain discovery keys
        self.battery_instances = battery_instances or [277, 278]
        
        # Solar panel max watts per model
        self.solar_max_watts = {"a057": 800}  # SmartSolar 100/50
    
    @property
    def name(self) -> str:
        return "victron"
    
    def _fetch_diagnostics(self, timeout: int = 15) -> Optional[Dict]:
        """Fetch diagnostics data from VRM API."""
        if not self.token or not self.installation_id:
            return None
        
        url = f"{self._base_url}/installations/{self.installation_id}/diagnostics?count=1500"
        headers = {"x-authorization": f"Token {self.token}"}
        
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode())
            
            if not data.get("success"):
                return None
            
            return data
        except Exception as e:
            say("victron", e, "no reading from it")
            return None
    
    def _index_records(self, records: List[Dict]) -> Dict[str, Dict]:
        """Index records by code+instance for easy lookup."""
        by_key = {}
        for r in records:
            key = f"{r.get('code')}_{r.get('instance')}"
            by_key[key] = r
        return by_key

    def _find_instances(self, by_key: Dict, code_prefix: str) -> List[int]:
        """Discover all device instances for a given VRM code prefix."""
        prefix = f"{code_prefix}_"
        instances = []
        for key in by_key:
            if key.startswith(prefix):
                try:
                    instances.append(int(key[len(prefix):]))
                except ValueError:
                    pass
        return sorted(instances)

    def _device(self, by_key: Dict, *codes: str) -> Optional[int]:
        """The instance that sends the most of these codes, or None. Its number is
        another one in every installation."""
        sent = [inst for code in codes for inst in self._find_instances(by_key, code)]
        return max(sorted(set(sent)), key=sent.count, default=None)
    
    def get_status(self) -> Optional[Dict]:
        """Get complete Victron system status."""
        raw = self._fetch_diagnostics()
        if not raw:
            return None
        
        records = raw.get("records", [])
        by_key = self._index_records(records)
        
        data = {
            "batteries": [],
            "tanks": [],
            "temperatures": [],
            "multiplus": self._parse_multiplus(by_key),
            "solar": [],
            "dcdc": [],
            "dc_system": None,
            "ac_consumption": {"l1": None, "l2": None},
            "system_state": None,
            "alternator": None,
            "battery_aggregate": None,
        }
        
        # System state (instance 0)
        if "bst_0" in by_key:
            data["system_state"] = by_key["bst_0"].get("formattedValue")
        
        # Individual batteries first (needed for aggregate calculation)
        # Discover dynamically; exclude instance 100 (aggregate SmartShunt)
        battery_instances = [i for i in self._find_instances(by_key, "SOC") if i != 100] or self.battery_instances
        for inst in battery_instances:
            battery = self._parse_battery(by_key, inst)
            if battery:
                data["batteries"].append(battery)
        
        # Compute battery aggregate from individual batteries + SmartShunt current
        data["battery_aggregate"] = self._compute_battery_aggregate(data["batteries"], by_key)
        
        # DC System
        if "dc_0" in by_key:
            data["dc_system"] = by_key["dc_0"].get("rawValue")
        
        # AC Consumption
        if "a1_0" in by_key:
            data["ac_consumption"]["l1"] = by_key["a1_0"].get("rawValue")
        if "a2_0" in by_key:
            data["ac_consumption"]["l2"] = by_key["a2_0"].get("rawValue")
        
        # Solar MPPTs (discover dynamically by PVP_ presence)
        for inst in self._find_instances(by_key, "PVP"):
            solar = self._parse_solar(by_key, inst)
            if solar:
                data["solar"].append(solar)

        # DC-DC converters (discover dynamically by Dccn_ presence)
        for inst in self._find_instances(by_key, "Dccn"):
            dcdc = self._parse_dcdc(by_key, inst)
            if dcdc:
                data["dcdc"].append(dcdc)
        
        # Alternator charger
        data["alternator"] = self._parse_alternator(by_key)
        
        # Temperature sensors (discover dynamically by tsT_ presence)
        for inst in self._find_instances(by_key, "tsT"):
            temp = self._parse_temperature(by_key, inst)
            if temp:
                data["temperatures"].append(temp)

        # Tanks (discover dynamically by tl_ presence, filter stale data)
        one_week_ago = time.time() - (7 * 24 * 60 * 60)
        for inst in self._find_instances(by_key, "tl"):
            tank = self._parse_tank(by_key, inst, one_week_ago)
            if tank:
                data["tanks"].append(tank)
        
        # The service answers with the last it was sent, even when the system
        # itself has been off for months: the newest record says how old that is
        sent = [r.get("timestamp") for r in records if isinstance(r.get("timestamp"), (int, float))]
        if sent:
            data["_meta"] = {"read": datetime.fromtimestamp(max(sent)).isoformat(timespec="seconds")}
        return data
    
    def _parse_battery_aggregate(self, by_key: Dict) -> Optional[Dict]:
        """Parse aggregate SmartShunt (instance 100)."""
        if "I_100" not in by_key:
            return None
        
        current = by_key["I_100"].get("rawValue", 0)
        voltage = by_key.get("V_100", {}).get("rawValue", 0)
        
        return {
            "name": by_key.get("Bcn_100", {}).get("formattedValue", "Battery Bank"),
            "current": current,
            "voltage": voltage,
            "power": round(voltage * current, 1) if voltage and current else 0
        }
    
    def _compute_battery_aggregate(self, batteries: List[Dict], by_key: Dict) -> Optional[Dict]:
        """Compute battery bank aggregate from individual batteries.
        
        Combines individual battery data for a bank-level view:
        - SOC: Average of all batteries (or minimum for conservative estimate)
        - Voltage: Average voltage
        - Current: From SmartShunt aggregate (instance 100) if available
        - Capacity: Sum of all battery capacities
        - Health: Minimum health (weakest link)
        """
        if not batteries:
            # Fall back to SmartShunt-only aggregate
            return self._parse_battery_aggregate(by_key)
        
        # Get current/power from SmartShunt aggregate (more accurate for total flow)
        shunt_current = by_key.get("I_100", {}).get("rawValue", 0)
        shunt_voltage = by_key.get("V_100", {}).get("rawValue")
        
        # Calculate aggregates from individual batteries
        socs = [b.get("soc") for b in batteries if b.get("soc") is not None]
        voltages = [b.get("voltage") for b in batteries if b.get("voltage") is not None]
        capacities = [b.get("capacity_ah") for b in batteries if b.get("capacity_ah") is not None]
        healths = [b.get("health") for b in batteries if b.get("health") is not None]
        
        avg_soc = round(sum(socs) / len(socs), 1) if socs else None
        min_soc = min(socs) if socs else None
        avg_voltage = round(sum(voltages) / len(voltages), 2) if voltages else shunt_voltage
        total_capacity = round(sum(capacities), 1) if capacities else None
        min_health = min(healths) if healths else None
        
        # Use shunt voltage if available, otherwise average from batteries
        voltage = shunt_voltage if shunt_voltage else avg_voltage
        power = round(voltage * shunt_current, 1) if voltage and shunt_current else 0
        
        return {
            "name": "Battery Bank",
            "soc": avg_soc,
            "soc_min": min_soc,  # Conservative estimate
            "voltage": voltage,
            "current": shunt_current,
            "power": power,
            "capacity_ah": total_capacity,
            "health": min_health,
            "battery_count": len(batteries),
        }
    
    def _parse_battery(self, by_key: Dict, inst: int) -> Optional[Dict]:
        """Parse battery (SmartShunt or BMS).
        
        Supports both SmartShunt and actual battery BMS data.
        BMS batteries provide additional fields like cell voltages, capacity, and health.
        """
        soc_key = f"SOC_{inst}"
        if soc_key not in by_key:
            return None
        
        # Get the raw name and extract a cleaner display name
        raw_name = by_key.get(f"Bcn_{inst}", {}).get("formattedValue", f"Battery {inst}")
        # Clean up SerialBattery names: "SerialBattery(HumsiENK BLE) F9:E7" -> "Battery F9:E7"
        if "SerialBattery" in raw_name:
            # Extract just the last part (MAC suffix)
            parts = raw_name.split()
            display_name = f"Battery {parts[-1]}" if len(parts) > 1 else f"Battery {inst}"
        else:
            display_name = raw_name
        
        battery = {
            "name": display_name,
            "soc": by_key[soc_key].get("rawValue"),
            "voltage": by_key.get(f"V_{inst}", {}).get("rawValue"),
            "current": by_key.get(f"I_{inst}", {}).get("rawValue"),
            "temperature": by_key.get(f"BT_{inst}", {}).get("rawValue"),
        }
        
        # Additional BMS fields (if available)
        if f"ca_{inst}" in by_key:
            battery["capacity_ah"] = by_key[f"ca_{inst}"].get("rawValue")
        if f"SOH_{inst}" in by_key:
            battery["health"] = by_key[f"SOH_{inst}"].get("rawValue")
        if f"NrC_{inst}" in by_key:
            battery["cell_count"] = by_key[f"NrC_{inst}"].get("rawValue")
        if f"mcV_{inst}" in by_key:
            battery["min_cell_voltage"] = by_key[f"mcV_{inst}"].get("rawValue")
        if f"McV_{inst}" in by_key:
            battery["max_cell_voltage"] = by_key[f"McV_{inst}"].get("rawValue")
        if f"mcT_{inst}" in by_key:
            battery["min_cell_temp"] = by_key[f"mcT_{inst}"].get("rawValue")
        if f"McT_{inst}" in by_key:
            battery["max_cell_temp"] = by_key[f"McT_{inst}"].get("rawValue")
        
        return battery
    
    def _parse_multiplus(self, by_key: Dict) -> Dict:
        """Parse MultiPlus inverter/charger."""
        inst = self._device(by_key, "IP1", "OP1", "vcs", "CV", "CI", "s", "AI", "AILIM")
        data = {
            "ac_in_l1": by_key.get(f"IP1_{inst}", {}).get("rawValue"),
            "ac_in_l2": by_key.get(f"IP2_{inst}", {}).get("rawValue"),
            "ac_out_l1": by_key.get(f"OP1_{inst}", {}).get("rawValue"),
            "ac_out_l2": by_key.get(f"OP2_{inst}", {}).get("rawValue"),
            "charge_state": by_key.get(f"vcs_{inst}", {}).get("formattedValue"),
            "dc_voltage": by_key.get(f"CV_{inst}", {}).get("rawValue"),
            "dc_current": by_key.get(f"CI_{inst}", {}).get("rawValue"),
            "switch_position": by_key.get(f"s_{inst}", {}).get("formattedValue"),
            "switch_position_raw": by_key.get(f"s_{inst}", {}).get("rawValue"),
            "active_input": by_key.get(f"AI_{inst}", {}).get("formattedValue"),
            "current_limit": by_key.get(f"AILIM_{inst}", {}).get("rawValue"),
        }
        
        # Calculate DC power
        if data["dc_voltage"] and data["dc_current"]:
            data["dc_power"] = round(data["dc_voltage"] * data["dc_current"], 1)
        
        # On shore power detection
        active_input_raw = by_key.get(f"AI_{inst}", {}).get("rawValue")
        data["on_shore"] = active_input_raw in [0, 1] if active_input_raw is not None else None
        
        return data
    
    def _parse_solar(self, by_key: Dict, inst: int) -> Optional[Dict]:
        """Parse Solar MPPT."""
        pv_key = f"PVP_{inst}"
        if pv_key not in by_key:
            return None
        
        model = by_key.get(f"ScM_{inst}", {}).get("rawValue", "")
        max_watts = self.solar_max_watts.get(model, 800)
        
        return {
            "name": by_key.get(f"Sccn_{inst}", {}).get("formattedValue", f"Solar {inst}"),
            "power": by_key[pv_key].get("rawValue"),
            "voltage": by_key.get(f"PVV_{inst}", {}).get("rawValue"),
            "current": by_key.get(f"ScI_{inst}", {}).get("rawValue"),
            "yield_today": by_key.get(f"YT_{inst}", {}).get("rawValue"),
            "state": by_key.get(f"ScMm_{inst}", {}).get("formattedValue"),
            "model": model,
            "max_watts": max_watts,
        }
    
    def _parse_dcdc(self, by_key: Dict, inst: int) -> Optional[Dict]:
        """Parse Orion XS DC-DC converter."""
        name_key = f"Dccn_{inst}"
        if name_key not in by_key:
            return None
        
        return {
            "name": by_key.get(name_key, {}).get("formattedValue", f"DC-DC {inst}"),
            "state": by_key.get(f"DcS_{inst}", {}).get("formattedValue"),
            "input_voltage": by_key.get(f"DciV_{inst}", {}).get("rawValue"),
            "output_voltage": by_key.get(f"DcoV_{inst}", {}).get("rawValue"),
        }
    
    def _parse_alternator(self, by_key: Dict) -> Optional[Dict]:
        """Parse Orion XS Alternator charger."""
        inst = self._device(by_key, "alcn", "alI")
        if inst is None:
            return None
        
        data = {
            "name": by_key.get(f"alcn_{inst}", {}).get("formattedValue", "Alternator"),
            "state": by_key.get(f"als_{inst}", {}).get("formattedValue"),
            "input_voltage": by_key.get(f"aliV_{inst}", {}).get("rawValue"),
            "input_power": by_key.get(f"aliP_{inst}", {}).get("rawValue"),
            "output_voltage": by_key.get(f"alV_{inst}", {}).get("rawValue"),
            "output_current": by_key.get(f"alI_{inst}", {}).get("rawValue"),
            "charged_ah": by_key.get(f"alah_{inst}", {}).get("rawValue"),
        }
        
        # Calculate output power
        if data["output_voltage"] and data["output_current"]:
            data["output_power"] = round(data["output_voltage"] * data["output_current"], 1)
        
        return data
    
    def _parse_temperature(self, by_key: Dict, inst: int) -> Optional[Dict]:
        """Parse temperature sensor."""
        temp_key = f"tsT_{inst}"
        if temp_key not in by_key:
            return None
        
        status = by_key.get(f"tsS_{inst}", {}).get("formattedValue", "OK")
        
        return {
            "name": by_key.get(f"tscn_{inst}", {}).get("formattedValue", f"Temp {inst}"),
            "temperature": by_key[temp_key].get("rawValue"),
            "status": status,
            "warning": status.upper() != "OK",
        }
    
    def _parse_tank(self, by_key: Dict, inst: int, 
                    stale_threshold: float) -> Optional[Dict]:
        """Parse tank sensor."""
        level_key = f"tl_{inst}"
        if level_key not in by_key:
            return None
        
        # Skip stale data
        tank_record = by_key[level_key]
        last_seen = tank_record.get("timestamp", 0)
        if last_seen and last_seen < stale_threshold:
            return None
        
        status = by_key.get(f"ts_{inst}", {}).get("formattedValue", "OK")
        
        return {
            "name": by_key.get(f"tcn_{inst}", {}).get("formattedValue", f"Tank {inst}"),
            "level": by_key[level_key].get("rawValue"),
            "type": by_key.get(f"tf_{inst}", {}).get("formattedValue", "Unknown"),
            "status": status,
            "warning": status.upper() != "OK",
        }
