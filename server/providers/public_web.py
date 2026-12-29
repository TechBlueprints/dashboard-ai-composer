"""Opening an address that somebody else wrote.

A tag on the public map, a web page's picture and a model's answer all bring
addresses with them, and such an address can name a machine on the home
network, by number or by a name that leads there. A router or a camera may act
on a plain GET. open_public() looks at who answered before it sends anything,
so a redirect and a name that changes between two lookups are covered too.
"""

import http.client
import ipaddress
import socket
import urllib.request


def _is_public(ip: str) -> bool:
    address = ipaddress.ip_address(ip.partition("%")[0])
    return address.is_global and not address.is_multicast


def _connect(address, *args, **kwargs):
    sock = socket.create_connection(address, *args, **kwargs)
    peer = sock.getpeername()[0]
    if not _is_public(peer):
        sock.close()
        raise OSError(f"{address[0]} is at {peer}, which is not a public address")
    return sock


class _HTTPConnection(http.client.HTTPConnection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._create_connection = _connect


class _HTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._create_connection = _connect


class _HTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, req):
        return self.do_open(_HTTPConnection, req)


class _HTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_HTTPSConnection, req)


# Not build_opener(): that one also follows a redirect to ftp:
_opener = urllib.request.OpenerDirector()
for _handler in (_HTTPHandler, _HTTPSHandler, urllib.request.HTTPRedirectHandler,
                 urllib.request.HTTPDefaultErrorHandler, urllib.request.HTTPErrorProcessor,
                 urllib.request.UnknownHandler):
    _opener.add_handler(_handler())


def open_public(request, timeout: float):
    """urlopen() for http and https addresses on the public internet only."""
    return _opener.open(request, timeout=timeout)
