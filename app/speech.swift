// gaze-speech: what Gaze Bridge needs from macOS that Python can't reach.
//
//   gaze-speech locales                         {"available": true, "locales": ["en-US", ...]}
//   gaze-speech prepare en-US pt-PT             downloads the languages, once
//   gaze-speech transcribe en-US pt-PT -- Ana   16 kHz mono Int16 sound on stdin; likely words after --
//   gaze-speech ask-key openai                  asks for an API key (texts as JSON on stdin), keeps it in the Keychain
//   gaze-speech key openai                      that key
//
// Speech uses macOS 26's SpeechAnalyzer: offline, no permission. With two languages both
// listen, and the one that is surer of its words wins.
import AppKit
import AVFoundation
import Speech

func out(_ d: [String: Any]) {
    FileHandle.standardOutput.write(try! JSONSerialization.data(withJSONObject: d) + Data("\n".utf8))
}

func fail(_ why: String) -> Never {
    out(["error": why])
    exit(1)
}

// ------------------------------------------------------------------ speech
@available(macOS 26, *)
struct Ear {
    let locale: Locale
    let module: any SpeechModule
    let heard: Task<[(String, Double)], Error>

    /// The newer transcriber where it knows the language, else the one behind Dictation.
    static func module(_ id: String) async -> (Locale, any SpeechModule)? {
        let l = Locale(identifier: id)
        if SpeechTranscriber.isAvailable, let s = await SpeechTranscriber.supportedLocale(equivalentTo: l) {
            return (s, SpeechTranscriber(locale: s, transcriptionOptions: [], reportingOptions: [],
                                         attributeOptions: [.transcriptionConfidence]))
        }
        if let s = await DictationTranscriber.supportedLocale(equivalentTo: l) {
            return (s, DictationTranscriber(locale: s, contentHints: [], transcriptionOptions: [.punctuation],
                                            reportingOptions: [], attributeOptions: [.transcriptionConfidence]))
        }
        return nil
    }

    static func runs(_ t: AttributedString) -> [(String, Double)] {
        t.runs.map { (String(t[$0.range].characters), $0.transcriptionConfidence ?? 0) }
    }

    init(_ locale: Locale, _ module: any SpeechModule) {
        self.locale = locale
        self.module = module
        heard = Task {
            var all: [(String, Double)] = []
            if let m = module as? SpeechTranscriber {
                for try await r in m.results { all += Ear.runs(r.text) }
            } else if let m = module as? DictationTranscriber {
                for try await r in m.results { all += Ear.runs(r.text) }
            }
            return all
        }
    }
}

@available(macOS 26, *)
func locales() async {
    var ids = Set<String>()
    if SpeechTranscriber.isAvailable {
        for l in await SpeechTranscriber.supportedLocales { ids.insert(l.identifier(.bcp47)) }
    }
    for l in await DictationTranscriber.supportedLocales { ids.insert(l.identifier(.bcp47)) }
    out(["available": !ids.isEmpty, "locales": ids.filter { !$0.hasPrefix("mul") }.sorted()])
}

@available(macOS 26, *)
func prepare(_ ids: [String]) async throws {
    let known = await withTaskGroup(of: String?.self) { g in
        for id in ids { g.addTask { await Ear.module(id)?.0.identifier } }
        return await g.reduce(into: Set<String>()) { if let x = $1 { $0.insert(x) } }
    }
    // macOS keeps a few languages per app: let go of the ones not spoken any more
    for l in await AssetInventory.reservedLocales where !known.contains(l.identifier) {
        _ = await AssetInventory.release(reservedLocale: l)
    }
    var ready: [String] = [], why = ""
    for id in ids {                              // no internet for one doesn't cost the other
        guard let (_, m) = await Ear.module(id) else { why = "unsupported: \(id)"; continue }
        do {
            if let r = try await AssetInventory.assetInstallationRequest(supporting: [m]) { try await r.downloadAndInstall() }
            ready.append(id)
        } catch { why = error.localizedDescription }
    }
    out(["ready": ready, "error": why])
}

@available(macOS 26, *)
func transcribe(_ ids: [String], _ likely: [String]) async throws {
    let sound = FileHandle.standardInput.readDataToEndOfFile()
    let n = sound.count / 2
    let from = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: 16000, channels: 1, interleaved: true)!
    guard n > 0, let buffer = AVAudioPCMBuffer(pcmFormat: from, frameCapacity: AVAudioFrameCount(n)) else { fail("no sound") }
    buffer.frameLength = AVAudioFrameCount(n)
    sound.withUnsafeBytes { _ = memcpy(buffer.int16ChannelData![0], $0.baseAddress!, n * 2) }

    var ears: [Ear] = []
    for id in ids { if let (l, m) = await Ear.module(id) { ears.append(Ear(l, m)) } }
    guard !ears.isEmpty else { fail("unsupported language") }
    let modules = ears.map(\.module)
    guard let format = await SpeechAnalyzer.bestAvailableAudioFormat(compatibleWith: modules, considering: from) else {
        fail("not installed")
    }
    var input = buffer
    if format != from {
        let cap = AVAudioFrameCount(Double(n) * format.sampleRate / 16000) + 4096
        guard let c = AVAudioConverter(from: from, to: format), let b = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: cap)
        else { fail("sound format") }
        var given = false
        var err: NSError?
        c.convert(to: b, error: &err) { _, status in
            status.pointee = given ? .endOfStream : .haveData
            defer { given = true }
            return given ? nil : buffer
        }
        if let err { throw err }
        input = b
    }
    let analyzer = SpeechAnalyzer(modules: modules)
    if !likely.isEmpty {
        let context = AnalysisContext()
        context.contextualStrings[.general] = likely
        try await analyzer.setContext(context)
    }
    let one = AsyncStream<AnalyzerInput> { $0.yield(AnalyzerInput(buffer: input)); $0.finish() }
    if let end = try await analyzer.analyzeSequence(one) {
        try await analyzer.finalizeAndFinish(through: end)
    } else {
        await analyzer.cancelAndFinishNow()
    }
    var best: (text: String, lang: String, sure: Double) = ("", "", -1)
    var all: [[String]] = []
    for e in ears {
        let words = try await e.heard.value.filter { !$0.0.trimmingCharacters(in: .whitespaces).isEmpty || $0.1 > 0 }
        let text = words.map(\.0).joined().trimmingCharacters(in: .whitespacesAndNewlines)
        let letters = words.reduce(0.0) { $0 + Double($1.0.count) }
        let sure = text.isEmpty ? -0.5 : words.reduce(0.0) { $0 + $1.1 * Double($1.0.count) } / max(letters, 1)
        let lang = e.locale.identifier(.bcp47)
        all.append([text, lang])
        if sure > best.sure { best = (text, lang, sure) }
    }
    out(["text": best.text, "lang": best.lang, "sure": best.sure, "all": all])
}

// ------------------------------------------------------------------ keys
func item(_ service: String) -> [CFString: Any] {
    [kSecClass: kSecClassGenericPassword, kSecAttrService: "Gaze Bridge", kSecAttrAccount: service]
}

func saveKey(_ service: String, _ key: String?) -> Bool {
    SecItemDelete(item(service) as CFDictionary)
    guard let key else { return true }
    var q = item(service)
    q[kSecValueData] = Data(key.utf8)
    q[kSecAttrLabel] = "Gaze Bridge: \(service)"
    return SecItemAdd(q as CFDictionary, nil) == errSecSuccess
}

func readKey(_ service: String) -> String? {
    var q = item(service)
    q[kSecReturnData] = true
    var r: CFTypeRef?
    guard SecItemCopyMatching(q as CFDictionary, &r) == errSecSuccess, let d = r as? Data else { return nil }
    return String(data: d, encoding: .utf8)
}

final class Link: NSObject {
    var url: URL?
    @objc func open(_ sender: Any?) { if let url { NSWorkspace.shared.open(url) } }
}

@MainActor func askKey(_ service: String) {
    let t = (try? JSONSerialization.jsonObject(with: FileHandle.standardInput.readDataToEndOfFile())) as? [String: String] ?? [:]
    let app = NSApplication.shared
    app.setActivationPolicy(.accessory)
    let bar = NSMenu(), edit = NSMenuItem(), menu = NSMenu()      // without an Edit menu, Command-V does nothing
    menu.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
    menu.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
    menu.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
    menu.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
    edit.submenu = menu
    bar.addItem(edit)
    app.mainMenu = bar

    let a = NSAlert()
    a.messageText = t["title"] ?? service
    a.informativeText = t["text"] ?? ""
    if let icon = t["icon"], let i = NSImage(contentsOfFile: icon) { a.icon = i }
    let field = NSSecureTextField(frame: NSRect(x: 0, y: 30, width: 300, height: 24))
    field.placeholderString = t["hint"]
    let link = Link()
    link.url = t["url"].flatMap(URL.init(string:))
    let get = NSButton(title: t["get"] ?? "", target: link, action: #selector(Link.open(_:)))
    get.isBordered = false
    get.contentTintColor = .linkColor
    get.sizeToFit()
    get.setFrameOrigin(NSPoint(x: 0, y: 2))
    let box = NSView(frame: NSRect(x: 0, y: 0, width: 300, height: 56))
    box.addSubview(field)
    box.addSubview(get)
    a.accessoryView = box
    a.addButton(withTitle: t["save"] ?? "Save")
    a.addButton(withTitle: t["cancel"] ?? "Cancel")
    if t["has"] == "1" { a.addButton(withTitle: t["remove"] ?? "Remove").hasDestructiveAction = true }
    a.window.initialFirstResponder = field
    a.window.level = .floating
    app.activate(ignoringOtherApps: true)
    let answer = a.runModal()
    let key = field.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)
    if answer == .alertThirdButtonReturn {
        out(["removed": saveKey(service, nil)])
    } else if answer == .alertFirstButtonReturn, !key.isEmpty, key.allSatisfy({ $0.isASCII && !$0.isWhitespace }) {
        out(["saved": saveKey(service, key)])
    } else {
        out([:])
    }
}

// ------------------------------------------------------------------ main
@main struct Main {
    @MainActor static func main() async {
        var a = Array(CommandLine.arguments.dropFirst())
        guard !a.isEmpty else { fail("what?") }
        let cmd = a.removeFirst()
        switch cmd {
        case "ask-key": askKey(a.first ?? "")
        case "key":
            guard let k = readKey(a.first ?? "") else { fail("no key") }
            out(["key": k])
        default:
            guard #available(macOS 26, *) else { return out(["available": false, "locales": [String](), "error": "needs macOS 26"]) }
            let cut = a.firstIndex(of: "--") ?? a.count
            do {
                switch cmd {
                case "locales": await locales()
                case "prepare": try await prepare(Array(a[..<cut]))
                case "transcribe": try await transcribe(Array(a[..<cut]), Array(a.dropFirst(cut + 1)))
                default: fail("what?")
                }
            } catch { fail(error.localizedDescription) }
        }
    }
}
