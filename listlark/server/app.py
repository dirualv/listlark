"""Starting and stopping the server.

It listens on 127.0.0.1 and nowhere else: the address is not a setting, so no mistake in a settings file can open
the app to the network. It can be started in three ways:

- by hand (`python3 -m listlark`): it takes the port and runs until it is stopped;
- by the operating system, on demand (macOS, see `listlark.service_macos`): macOS listens on the port and starts
  the server when the first request arrives, handing it the socket that is already open. After some minutes without
  requests the server stops, and macOS starts it again with the next one;
- by the operating system, when the user logs in (Linux and Windows, see `listlark.service_login`): it runs in the
  background until the session ends, or until it is told to stop (`stop_soon`).
"""

import os
import socket
import socketserver
import sys
import threading
import time
import webbrowser
from http.server import ThreadingHTTPServer

from .. import PYTHON, __version__, config, log, service_login
from . import handler

logger = log.get("server")

HOST = "127.0.0.1"
IDLE_CHECK_SECONDS = 30
ANSWER_SECONDS = 10
WINDOWS = os.name == "nt"

_running = None         # the server of this process, while it runs


class Server(ThreadingHTTPServer):
    """The HTTP server of the app.

    `routes` and `boot` replace where the route tables and the page's starting data come from (tests do that).
    `listener` is a socket that is already listening, to use instead of opening one.
    """

    daemon_threads = True
    # Connections that may wait to be taken: the page is some sixty files, and several windows may open at once. With the
    # five of Python's own, macOS turned some down and a window stayed blank
    request_queue_size = 128
    allow_reuse_port = False        # never share the port with another program, whatever the platform's default is
    # Elsewhere this only lets the server take its port again right after a restart. On Windows it would let a
    # second program listen on the port while this one has it, so there the port is taken for this program alone
    allow_reuse_address = not WINDOWS

    def __init__(self, address, routes=None, boot=None, listener=None):
        host, port = address
        if host != HOST:
            raise ValueError(f"The server only listens on {HOST}")
        if listener is not None and (listener.family != socket.AF_INET or listener.getsockname()[0] != HOST):
            raise ValueError(f"The server only takes a socket that listens on {HOST}")
        self.routes = handler.default_routes if routes is None else routes if callable(routes) else lambda: routes
        self.boot = boot or handler.default_boot
        self.last_use = time.monotonic()
        super().__init__((HOST, int(port)), handler.Handler, bind_and_activate=listener is None)
        if listener is not None:
            self.socket.close()
            self.socket = listener
            self.socket.setblocking(True)
            self.server_activate()          # with this length of the queue, not the one it came with
            self.server_address = listener.getsockname()
            self.server_name, self.server_port = HOST, self.server_address[1]

    def server_bind(self):
        if self.server_address[0] != HOST:
            raise ValueError(f"The server only listens on {HOST}")
        if WINDOWS:
            take_port_alone(self.socket)
        socketserver.TCPServer.server_bind(self)        # not the HTTP one: it would look this computer's name up
        self.server_name, self.server_port = HOST, self.server_address[1]

    def handle_error(self, request, client_address):
        error = sys.exc_info()[1]
        if isinstance(error, OSError):      # the client went away in the middle
            logger.debug("Connection lost: %s", type(error).__name__)
        else:
            logger.exception("Unexpected error while handling a connection")


def take_port_alone(listener):
    """Windows: no other program may listen on the port of this socket, before or after it is bound."""
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)


def launchd_sockets():
    """The sockets macOS (launchd) opened for this service and hands over when it starts it on demand. [] if the
    server was not started that way."""
    try:
        import ctypes       # here, not at the top: a Python built without it must still be able to run the server
        libsystem = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
        activate = libsystem.launch_activate_socket
    except (ImportError, OSError, AttributeError):
        return []
    activate.argtypes = [ctypes.c_char_p, ctypes.POINTER(ctypes.POINTER(ctypes.c_int)), ctypes.POINTER(ctypes.c_size_t)]
    activate.restype = ctypes.c_int
    descriptors, count = ctypes.POINTER(ctypes.c_int)(), ctypes.c_size_t(0)
    if activate(b"Listeners", ctypes.byref(descriptors), ctypes.byref(count)) != 0:
        return []
    sockets = [socket.socket(fileno=descriptors[i]) for i in range(count.value)]
    libsystem.free(descriptors)
    return sockets


def busy():
    """A sync, the AI meters, a reading of the replies or an automatic sync (until its notice) are at work: not the
    moment to stop, even if nobody is asking."""
    from .. import sync
    from ..replies import runner as replies_runner
    from ..schedule import runner as schedule_runner
    from ..scoring import runner
    return sync.is_running() or schedule_runner.is_running() or replies_runner.is_running() or runner.is_running()


def idle_seconds_allowed():
    """How long the server may go unused before it stops, or None if it never stops on its own."""
    minutes = config.get("server.idle_shutdown_minutes")
    if isinstance(minutes, bool) or not isinstance(minutes, (int, float)) or minutes <= 0:
        return None
    return minutes * 60


def should_stop(server):
    allowed = idle_seconds_allowed()
    return allowed is not None and time.monotonic() - server.last_use > allowed and not busy()


def watch_idle(server, every=IDLE_CHECK_SECONDS):
    """Stop the server once nobody has used it for a while. Only when the operating system starts it on demand."""
    while True:
        time.sleep(every)
        if should_stop(server):
            logger.info("Not used for %s minutes: stopping (the system starts the server again when it is needed)",
                        config.get("server.idle_shutdown_minutes"))
            server.shutdown()
            return


def stop_soon(after=0.3):
    """End the server of this process in a moment, once whoever asked has its answer. False if there is none."""
    server = _running
    if server is None:
        return False

    def stop():
        time.sleep(after)
        logger.info("Told to stop")
        server.shutdown()

    threading.Thread(target=stop, daemon=True, name="listlark-stop").start()
    return True


def _port(port):
    port = config.get("server.port") if port is None else port
    if isinstance(port, bool) or not isinstance(port, int) or not 0 <= port <= 65535:
        raise ValueError("The port must be a number between 1 and 65535")
    return port


def already_running(port):
    """The version of the Listlark server that holds the port (started before, by hand or by the operating system), or
    None if it is another program. A service that was asleep needs a few seconds to answer."""
    from .. import service_macos        # its question works on every system
    return service_macos.running_version(port, timeout=ANSWER_SECONDS) if port > 0 else None


def how_to_update(port):
    """What to do so that this version is the one that runs, and not the one that holds the port."""
    from .. import service_macos
    on_demand = service_macos.installed_service()
    if port in (on_demand and on_demand.port, service_login.running_port()):
        return f"To put this one in its place: {PYTHON} -m listlark service install"
    return "Stop that one (Ctrl+C in its window) and start this one again."


def serve(port=None, launchd=False, open_browser=False, background=False):
    """Run the server until it is stopped. Returns the exit status of the program: 0, or 1 if it could not start.

    `port`: the one in the settings if None. `launchd`: take the socket macOS hands over, if there is one, and stop
    after a while without use. `background`: started by the system when the user logged in. `open_browser`: show the
    page in the browser once the server is up. If a Listlark server already holds the port, its page is opened instead
    (status 0); another program there is an error.
    """
    global _running
    try:
        port = _port(port)
    except ValueError as e:
        print(e, file=sys.stderr)
        return 1
    inherited = launchd_sockets() if launchd else []
    for extra in inherited[1:]:
        extra.close()
    try:
        server = Server((HOST, port), listener=inherited[0] if inherited else None)
    except ValueError as e:
        logger.error("%s", e)
        return 1
    except OSError:
        running = None if inherited else already_running(port)
        if running is not None:
            address = f"http://{HOST}:{port}"
            print(f"Listlark is already running at {address}", flush=True)
            if running != __version__:
                print(f"It is version {running or 'unknown'}, and this one is {__version__}. {how_to_update(port)}",
                      flush=True)
            if open_browser:
                webbrowser.open(address)
            return 0
        print(f"Port {port} is in use: is Listlark already running?", file=sys.stderr)
        return 1
    address = f"http://{HOST}:{server.server_port}"
    _running = server
    if background:
        service_login.started(server.server_port)
    from ..schedule import runner as schedule_runner
    schedule_runner.server_started()        # the clock of the automatic sync, or the macOS job that keeps it
    if background:
        logger.info("Started in the background at %s", address)
    elif inherited:
        threading.Thread(target=watch_idle, args=(server,), daemon=True).start()
        logger.info("Started by the operating system at %s", address)
    else:
        logger.info("Started at %s", address)
        print(f"Listlark is running at {address} (Ctrl+C to stop it)", flush=True)
    if open_browser:
        threading.Thread(target=webbrowser.open, args=(address,), daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        schedule_runner.stop_scheduler()
        server.server_close()
        _running = None
        if background:
            service_login.ended()
    return 0
