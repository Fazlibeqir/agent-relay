"""The app's side of the memory guard (#85): the same reading and the same settings the relay uses for its lanes (template/relay-memory.py, loaded from the app's own copy),
used before the app starts a Godot run for the person. It only ever holds a run back; unreadable memory or a floor of 0 never does."""
import importlib.util

import appapi

_MODULE = {}


def core():
    if "m" not in _MODULE:
        spec = importlib.util.spec_from_file_location("relay_memory_tool", appapi.TEMPLATE / "relay-memory.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _MODULE["m"] = module
    return _MODULE["m"]


def check(relay):
    """{"ok": bool, "freeMB", "floorMB", "message"}: ok when free memory (the smaller of free RAM and free commit charge) is at least the floor kept for the person's own programs."""
    tool = core()
    free, conf = tool.usable_mb(tool.read()), tool.settings(relay)
    if free is None or conf["floorMB"] == 0 or free >= conf["floorMB"]:
        return {"ok": True, "freeMB": free, "floorMB": conf["floorMB"], "message": ""}
    gb = lambda mb: "%.1f GB" % (mb / 1024)                                                              # noqa: E731
    return {"ok": False, "freeMB": free, "floorMB": conf["floorMB"],
            "message": "Only %s of memory is free, and %s is kept for your own programs, so this run did not start. Close something big (a browser with many tabs is the usual cause) and run it again. "
                       "You can change the amount with memoryFloorMB in relay.settings.json (0 turns the check off)." % (gb(free), gb(conf["floorMB"]))}
