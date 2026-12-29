/**
 * Form factor detection — which layout feed does this display want?
 *
 * The server spools one layout per form factor (layout.landscape,
 * layout.portrait). Orientation is the only distinction today; finer form
 * factors (e.g. "small-landscape") just need a new name here plus a config
 * entry in [layout] form_factors.
 */

import { useEffect, useState } from "react";

export type FormFactor = "landscape" | "portrait";

export function currentFormFactor(): FormFactor {
  return window.innerHeight > window.innerWidth ? "portrait" : "landscape";
}

export function useFormFactor(): FormFactor {
  const [formFactor, setFormFactor] = useState<FormFactor>(currentFormFactor);
  useEffect(() => {
    const onResize = () => setFormFactor(currentFormFactor());
    window.addEventListener("resize", onResize);
    window.addEventListener("orientationchange", onResize);
    return () => {
      window.removeEventListener("resize", onResize);
      window.removeEventListener("orientationchange", onResize);
    };
  }, []);
  return formFactor;
}
