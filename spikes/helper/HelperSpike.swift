// Week 1 task 8: Swift helper feasibility spikes. Standalone; not part of Evie.app.
// Built by ./build.sh into a signed accessory app (EvieHelperSpike.app, com.evie-assistant.helper-spike) and launched
// with `open`, so macOS attributes permissions to THIS bundle, as it will for Evie's helper, not to Terminal.
//
//   status       Accessibility trust, Input Monitoring preflight, event-posting preflight. Never prompts.
//   tap N        two listen-only session taps (keyboard; mouse/trackpad) for N seconds. Prints COUNTS only:
//                never key codes, characters or positions.
//   hotkey N     Carbon RegisterEventHotKey(Control+Option+E) for N seconds; prints PTT_DOWN / PTT_UP.
//                (Not Control+Option+Space: that is macOS's default "next input source" shortcut.)

import AppKit
import ApplicationServices
import Carbon
import CoreGraphics
import Foundation

func say(_ line: String) { print(line); fflush(stdout) }

func permissionLine() -> String {
    "AX_TRUSTED=\(AXIsProcessTrusted()) INPUT_MONITORING_PREFLIGHT=\(CGPreflightListenEventAccess()) " +
    "POST_EVENT_PREFLIGHT=\(CGPreflightPostEventAccess())"
}

func header(_ mode: String) {
    say("MODE=\(mode) BUNDLE=\(Bundle.main.bundleIdentifier ?? "none") PID=\(getpid()) " +
        "MACOS=\(ProcessInfo.processInfo.operatingSystemVersionString)")
    say(permissionLine())
}

func runFor(seconds: Double, then finish: @escaping () -> Void) {
    let app = NSApplication.shared
    app.setActivationPolicy(.accessory)                     // no Dock icon, no menu bar, no windows
    Timer.scheduledTimer(withTimeInterval: seconds, repeats: false) { _ in finish(); exit(0) }
    app.run()
}

func mask(_ types: [CGEventType]) -> CGEventMask { types.reduce(0) { $0 | (CGEventMask(1) << CGEventMask($1.rawValue)) } }

// --- (a) listen-only event taps: counts only ---

var keyboardEvents = 0, pointerEvents = 0, tapDisabled = 0

let countEvent: CGEventTapCallBack = { _, type, event, _ in
    switch type {
    case .keyDown, .keyUp, .flagsChanged: keyboardEvents += 1
    case .tapDisabledByTimeout, .tapDisabledByUserInput: tapDisabled += 1
    default: pointerEvents += 1
    }
    return Unmanaged.passUnretained(event)                  // listen-only: never modified, never consumed
}

func makeTap(_ name: String, _ types: [CGEventType]) -> CFMachPort? {
    let tap = CGEvent.tapCreate(tap: .cgSessionEventTap, place: .headInsertEventTap, options: .listenOnly,
                                eventsOfInterest: mask(types), callback: countEvent, userInfo: nil)
    say("TAP_\(name)_CREATED=\(tap != nil)")
    if let tap {
        CFRunLoopAddSource(CFRunLoopGetMain(), CFMachPortCreateRunLoopSource(nil, tap, 0), .commonModes)
        CGEvent.tapEnable(tap: tap, enable: true)
    }
    return tap
}

func runTap(seconds: Double) {
    header("tap")
    let keyboard = makeTap("KEYBOARD", [.keyDown, .keyUp, .flagsChanged])
    let pointer = makeTap("POINTER", [.leftMouseDown, .leftMouseUp, .rightMouseDown, .rightMouseUp, .mouseMoved,
                                      .leftMouseDragged, .scrollWheel, .otherMouseDown, .otherMouseUp])
    say("LISTENING \(Int(seconds))s: type a few keys and move the mouse/trackpad now (only counts are recorded)")
    runFor(seconds: seconds) {
        say("KEYBOARD_EVENTS_SEEN=\(keyboardEvents) POINTER_EVENTS_SEEN=\(pointerEvents) TAP_DISABLED_EVENTS=\(tapDisabled)")
        say("RESULT keyboard_tap=\(keyboard != nil && keyboardEvents > 0 ? "WORKS" : "NO_EVENTS") " +
            "pointer_tap=\(pointer != nil && pointerEvents > 0 ? "WORKS" : "NO_EVENTS")")
        say(permissionLine())
    }
}

// --- (b) Carbon push-to-talk hot key ---

var hotKeyRef: EventHotKeyRef?
var pressedAt: Date?
var downs = 0, ups = 0

let hotKeyHandler: EventHandlerUPP = { _, event, _ in
    guard let event else { return OSStatus(eventNotHandledErr) }
    let kind = GetEventKind(event)
    if kind == UInt32(kEventHotKeyPressed) {
        downs += 1; pressedAt = Date()
        say("PTT_DOWN n=\(downs) frontmost=\(NSWorkspace.shared.frontmostApplication?.bundleIdentifier ?? "?")")
    } else if kind == UInt32(kEventHotKeyReleased) {
        ups += 1
        let held = pressedAt.map { Int(Date().timeIntervalSince($0) * 1000) } ?? -1
        say("PTT_UP n=\(ups) held_ms=\(held)")
    }
    return noErr
}

func runHotKey(seconds: Double) {
    header("hotkey")
    var types = [EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyPressed)),
                 EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyReleased))]
    let install = InstallEventHandler(GetApplicationEventTarget(), hotKeyHandler, 2, &types, nil, nil)
    let id = EventHotKeyID(signature: OSType(0x4556_4945), id: 1)                 // 'EVIE'
    let register = RegisterEventHotKey(UInt32(kVK_ANSI_E), UInt32(controlKey | optionKey), id,
                                       GetApplicationEventTarget(), 0, &hotKeyRef)
    say("HANDLER_INSTALLED status=\(install) HOTKEY_REGISTERED status=\(register) combo=Control+Option+E")
    say("LISTENING \(Int(seconds))s: switch to another app, then hold Control+Option+E and release, 3 times")
    runFor(seconds: seconds) {
        say("RESULT presses=\(downs) releases=\(ups) \(downs > 0 && downs == ups ? "WORKS" : "NO_CALLBACKS")")
        say(permissionLine())
        if let hotKeyRef { UnregisterEventHotKey(hotKeyRef) }
    }
}

let args = Array(CommandLine.arguments.dropFirst())
let seconds = args.count > 1 ? Double(args[1]) ?? 15 : 15
switch args.first {
case "status": header("status")
case "tap": runTap(seconds: seconds)
case "hotkey": runHotKey(seconds: seconds)
default: say("usage: EvieHelperSpike status | tap [seconds] | hotkey [seconds]"); exit(64)
}
