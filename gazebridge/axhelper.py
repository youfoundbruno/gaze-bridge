"""Accessibility lookup helper: reads {"x":..,"y":..} lines on stdin, writes the
element description as one JSON line on stdout. Runs as its own process (see
AXClient in tracker.py)."""
import json
import sys

from . import macos


def main():
    own_pid = int(sys.argv[1]) if len(sys.argv) > 1 else None
    macos.set_timeout(2.0)          # one frozen app must not block every lookup
    macos.enable_all_apps()
    for line in sys.stdin:
        n = None
        try:
            q = json.loads(line)
            n = q.get("id")
            cmd = q.get("cmd", "lookup")
            if cmd == "lookup":
                info = macos.element_at(float(q["x"]), float(q["y"]), own_pid)
            elif cmd == "press":
                info = {"result": macos.press_at(float(q["x"]), float(q["y"]))}
            elif cmd == "raise":
                info = {"result": macos.raise_window_at(float(q["x"]), float(q["y"]))}
            elif cmd == "focus_composer":
                info = {"result": macos.focus_composer(q["bundle"], q.get("strict", False))}
            elif cmd == "elements":
                info = macos.window_elements(float(q["x"]), float(q["y"]))
            elif cmd == "use_element":
                info = {"result": macos.use_element(q["batch"], int(q["n"]), q["how"])}
            else:
                info = {"error": f"unknown cmd {cmd}"}
        except Exception as e:
            info = {"error": repr(e)}
        sys.stdout.write(json.dumps({"id": n, "answer": info}, ensure_ascii=False, default=str) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
