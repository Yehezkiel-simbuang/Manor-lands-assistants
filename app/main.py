"""Run the assistant: python -m app.main"""

import ctypes
import socket
import sys
import threading
import webbrowser

HOST, PORT = "127.0.0.1", 8777
URL = f"http://{HOST}:{PORT}"


def main() -> int:
    ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # before any window exists
    sock = socket.socket()
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind((HOST, PORT))
    except OSError:
        print(f"The assistant is already running, or port {PORT} is used by another program. Try opening {URL}")
        return 1

    import uvicorn

    from .engine import Engine
    from .lang import tr
    from .overlay import Overlay
    from .store import Store
    from .web import create_app

    store = Store()
    overlay = Overlay()
    engine = Engine(store, lambda entry, rect: overlay.show(entry, rect, store.settings.overlay_seconds))
    server = uvicorn.Server(uvicorn.Config(create_app(engine), log_level="warning"))
    threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True).start()
    engine.start()
    print(tr(f"Asisten Manor Lords berjalan di {URL}\nTutup jendela ini untuk berhenti.",
             f"Manor Lords assistant is running at {URL}\nClose this window to stop it."), flush=True)
    if "--no-browser" not in sys.argv:
        webbrowser.open(URL)
    try:
        overlay.run()
    except KeyboardInterrupt:
        pass
    engine.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
