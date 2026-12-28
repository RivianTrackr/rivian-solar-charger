"""Knowing when this Mac is about to sleep and when it's awake again, through IOKit."""
from __future__ import annotations

import ctypes
import logging
import threading

CAN_SLEEP, WILL_SLEEP, POWERED_ON = 0xE0000270, 0xE0000280, 0xE0000300
log = logging.getLogger("solar-charger")


def handle(message: int, on_sleep, on_wake, allow) -> None:
    """macOS holds the sleep for up to 30 seconds until allow() is called, so it always is."""
    try:
        if message == WILL_SLEEP:
            on_sleep()
        elif message == POWERED_ON:
            on_wake()
    except Exception as e:
        log.warning("sleep or wake handling failed: %r", e)
    finally:
        if message in (CAN_SLEEP, WILL_SLEEP):
            allow()


def watch(on_sleep, on_wake) -> bool:
    """Call on_sleep() right before the Mac sleeps and on_wake() once it's fully awake, both on
    a thread of their own. Short background wakes don't count as awake. False if macOS refuses."""
    iokit = ctypes.CDLL("/System/Library/Frameworks/IOKit.framework/IOKit")
    cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    ptr, u32 = ctypes.c_void_p, ctypes.c_uint32
    callback_t = ctypes.CFUNCTYPE(None, ptr, u32, u32, ptr)
    iokit.IORegisterForSystemPower.argtypes = [ptr, ctypes.POINTER(ptr), callback_t, ctypes.POINTER(u32)]
    iokit.IORegisterForSystemPower.restype = u32
    iokit.IOAllowPowerChange.argtypes = [u32, ctypes.c_long]
    iokit.IONotificationPortGetRunLoopSource.argtypes = [ptr]
    iokit.IONotificationPortGetRunLoopSource.restype = ptr
    cf.CFRunLoopGetCurrent.restype = ptr
    cf.CFRunLoopAddSource.argtypes = [ptr, ptr, ptr]
    ready, ok = threading.Event(), []

    def run() -> None:
        root = 0

        @callback_t
        def callback(_ref, _service, message, arg):
            handle(message, on_sleep, on_wake, lambda: iokit.IOAllowPowerChange(root, arg or 0))

        port, notifier = ptr(), u32()
        root = iokit.IORegisterForSystemPower(None, ctypes.byref(port), callback, ctypes.byref(notifier))
        if root:
            ok.append(True)
            cf.CFRunLoopAddSource(cf.CFRunLoopGetCurrent(), iokit.IONotificationPortGetRunLoopSource(port),
                                  ptr.in_dll(cf, "kCFRunLoopCommonModes"))
        ready.set()
        if root:
            cf.CFRunLoopRun()

    threading.Thread(target=run, daemon=True, name="sleep-watch").start()
    ready.wait(5)
    return bool(ok)
