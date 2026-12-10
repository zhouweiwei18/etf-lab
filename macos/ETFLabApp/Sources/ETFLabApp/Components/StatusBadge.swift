import SwiftUI

struct StatusBadge: View {
    let text: String
    let tone: Tone
    var symbol: String? = nil
    var prominentGlass: Bool = false

    enum Tone {
        case green, orange, red, blue, gray

        var foreground: Color {
            switch self {
            case .green: Color(nsColor: .systemGreen)
            case .orange: Color(nsColor: .systemOrange)
            case .red: Color(nsColor: .systemRed)
            case .blue: Color(nsColor: .systemBlue)
            case .gray: .secondary
            }
        }

        var background: Color {
            foreground.opacity(0.13)
        }
    }

    init(_ text: String, tone: Tone, symbol: String? = nil, prominentGlass: Bool = false) {
        self.text = text
        self.tone = tone
        self.symbol = symbol
        self.prominentGlass = prominentGlass
    }

    init(state: String, prominentGlass: Bool = false) {
        self.text = Formatters.stateLabel(state)
        self.prominentGlass = prominentGlass
        switch state {
        case "active", "done", "filled", "pass":
            self.tone = .green
            self.symbol = "checkmark.circle.fill"
        case "paused", "partial", "queued", "unverified":
            self.tone = .orange
            self.symbol = "pause.circle.fill"
        case "running", "pending":
            self.tone = .blue
            self.symbol = "clock.fill"
        case "frozen", "failed", "rejected", "fail":
            self.tone = .red
            self.symbol = "exclamationmark.triangle.fill"
        case "stopped", "cancelled", "expired", "unconfigured":
            self.tone = .gray
            self.symbol = "minus.circle.fill"
        default:
            self.tone = .gray
            self.symbol = nil
        }
    }

    var body: some View {
        let content = HStack(spacing: 4) {
            if let symbol {
                Image(systemName: symbol)
                    .font(.caption2)
            }
            Text(text)
                .font(.caption.weight(.medium))
                .lineLimit(1)
        }
        .padding(.horizontal, 8)
        .padding(.vertical, 3)
        .foregroundStyle(tone.foreground)

        if prominentGlass {
            content
                .liquidGlass(in: Capsule(), tint: tone.foreground.opacity(0.14))
        } else {
            content
                .background(tone.background, in: Capsule())
                .overlay {
                    Capsule()
                        .strokeBorder(tone.foreground.opacity(0.20), lineWidth: 0.75)
                        .allowsHitTesting(false)
                }
        }
    }
}
