import Foundation

public struct AppLocaleOption: Identifiable, Hashable, Sendable {
    public let code: String
    public let displayName: String

    public var id: String { code }

    public init(code: String, displayName: String) {
        self.code = code
        self.displayName = displayName
    }
}

public final class LocalizationStore: ObservableObject {
    public static let supportedLocales: [AppLocaleOption] = [
        AppLocaleOption(code: "zh-CN", displayName: "简体中文"),
        AppLocaleOption(code: "zh-TW", displayName: "繁體中文"),
        AppLocaleOption(code: "en-US", displayName: "English"),
        AppLocaleOption(code: "ja-JP", displayName: "日本語"),
        AppLocaleOption(code: "ko-KR", displayName: "한국어"),
        AppLocaleOption(code: "fr-FR", displayName: "Français"),
        AppLocaleOption(code: "de-DE", displayName: "Deutsch"),
        AppLocaleOption(code: "it-IT", displayName: "Italiano"),
        AppLocaleOption(code: "ru-RU", displayName: "Русский"),
    ]

    @Published public var currentLocale: String

    private var dictionaries: [String: [String: String]] = [:]

    public init(
        localesDirectory: URL? = nil,
        preferredLocale: String? = nil,
        preferredLanguages: [String] = Locale.preferredLanguages
    ) {
        let dir = localesDirectory ?? Self.defaultBundleLocalesDirectory()
        self.dictionaries = Self.loadDictionaries(from: dir)
        if let explicit = preferredLocale,
           Self.supportedLocales.contains(where: { $0.code.caseInsensitiveCompare(explicit) == .orderedSame }) {
            self.currentLocale = Self.supportedLocales.first(where: {
                $0.code.caseInsensitiveCompare(explicit) == .orderedSame
            })?.code ?? "en-US"
        } else {
            self.currentLocale = Self.resolvePreferredLocale(from: preferredLanguages)
        }
    }

    public static func defaultBundleLocalesDirectory() -> URL? {
        Bundle.main.resourceURL?.appendingPathComponent("locales", isDirectory: true)
    }

    public static func loadDictionaries(from directory: URL?) -> [String: [String: String]] {
        guard let directory else { return [:] }
        var loaded: [String: [String: String]] = [:]
        for option in supportedLocales {
            let fileURL = directory.appendingPathComponent("\(option.code).json")
            guard let data = try? Data(contentsOf: fileURL),
                  let decoded = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
                continue
            }
            var strings: [String: String] = [:]
            for (k, v) in decoded {
                if let str = v as? String {
                    strings[k] = str
                }
            }
            loaded[option.code] = strings
        }
        return loaded
    }

    public static func resolvePreferredLocale(from preferredLanguages: [String]) -> String {
        for raw in preferredLanguages {
            let norm = raw.replacingOccurrences(of: "_", with: "-").lowercased()
            if norm.hasPrefix("zh-hant") || norm.hasPrefix("zh-tw") || norm.hasPrefix("zh-hk") || norm.hasPrefix("zh-mo") {
                return "zh-TW"
            }
            if norm.hasPrefix("zh") {
                return "zh-CN"
            }
            for option in supportedLocales where option.code != "zh-CN" && option.code != "zh-TW" {
                let prefix = option.code.split(separator: "-").first.map(String.init)?.lowercased() ?? ""
                if !prefix.isEmpty && (norm == option.code.lowercased() || norm.hasPrefix("\(prefix)-") || norm == prefix) {
                    return option.code
                }
            }
        }
        return "en-US"
    }

    public var loadedLocaleCodes: [String] {
        Array(dictionaries.keys).sorted()
    }

    public func string(_ key: String, args: [String] = []) -> String {
        let template = dictionaries[currentLocale]?[key]
            ?? dictionaries["en-US"]?[key]
            ?? dictionaries["zh-CN"]?[key]
            ?? key
        var result = template
        for (index, value) in args.enumerated() {
            result = result.replacingOccurrences(of: "{\(index)}", with: value)
        }
        return result
    }
}
