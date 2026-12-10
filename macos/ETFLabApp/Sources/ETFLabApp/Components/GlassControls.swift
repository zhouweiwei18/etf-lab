import SwiftUI

struct GlassSurface: ViewModifier {
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency
    var interactive = false

    @ViewBuilder
    func body(content: Content) -> some View {
        if reduceTransparency {
            content.background(Color(nsColor: .controlBackgroundColor), in: Capsule())
                .overlay {
                    Capsule().strokeBorder(Color.primary.opacity(0.18))
                        .allowsHitTesting(false)
                }
        } else {
            #if compiler(>=6.2)
            if #available(macOS 26.0, *) {
                content.glassEffect(.regular.interactive(interactive), in: Capsule())
            } else {
                fallback(content)
            }
            #else
            fallback(content)
            #endif
        }
    }

    private func fallback(_ content: Content) -> some View {
        content
            .background(.regularMaterial, in: Capsule())
            .overlay {
                Capsule().strokeBorder(
                    LinearGradient(colors: [.white.opacity(0.55), .primary.opacity(0.13)],
                                   startPoint: .topLeading, endPoint: .bottomTrailing)
                )
                .allowsHitTesting(false)
            }
    }
}

struct GlassSegmentedControl<Value: Hashable>: View {
    let title: String
    @Binding var selection: Value
    let options: [Value]
    let label: (Value) -> String

    @Namespace private var indicator
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency

    var body: some View {
        HStack(spacing: 2) {
            ForEach(options, id: \.self) { option in
                let selected = selection == option
                Button {
                    selection = option
                } label: {
                    Text(label(option))
                        .font(.caption.weight(selected ? .semibold : .medium))
                        .lineLimit(1)
                        .padding(.horizontal, 9)
                        .frame(maxWidth: .infinity, minHeight: 26)
                        .contentShape(Capsule())
                }
                .buttonStyle(GlassControlButtonStyle())
                .background {
                    if selected {
                        Capsule()
                            .fill(reduceTransparency ? Color(nsColor: .selectedControlColor) : Color.accentColor.opacity(0.17))
                            .overlay { Capsule().strokeBorder(Color.accentColor.opacity(0.30)) }
                            .matchedGeometryEffect(id: "selected", in: indicator)
                            .allowsHitTesting(false)
                    }
                }
                .accessibilityAddTraits(selected ? .isSelected : [])
            }
        }
        .padding(3)
        .modifier(GlassSurface())
        .animation(reduceMotion ? nil : .spring(response: 0.32, dampingFraction: 0.82), value: selection)
        .onMoveCommand { direction in
            guard let current = options.firstIndex(of: selection) else { return }
            switch direction {
            case .left where current > 0:
                selection = options[current - 1]
            case .right where current + 1 < options.count:
                selection = options[current + 1]
            default:
                break
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityLabel(title)
    }
}

struct GlassControlButtonStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        GlassControlButton(configuration: configuration)
    }

    private struct GlassControlButton: View {
        let configuration: Configuration
        @Environment(\.accessibilityReduceMotion) private var reduceMotion
        @Environment(\.isEnabled) private var enabled
        @State private var hovering = false

        var body: some View {
            configuration.label
                .background(Color.primary.opacity(enabled && hovering ? 0.07 : 0), in: Capsule())
                .opacity(enabled ? 1 : 0.5)
                .scaleEffect(enabled && configuration.isPressed && !reduceMotion ? 0.96 : 1)
                .animation(reduceMotion ? nil : .easeOut(duration: 0.14), value: configuration.isPressed)
                .animation(reduceMotion ? nil : .easeOut(duration: 0.14), value: hovering)
                .onHover { hovering = $0 }
        }
    }
}

struct GlassSelect<Value: Hashable>: View {
    let title: String
    @Binding var selection: Value
    let options: [Value]
    let label: (Value) -> String

    var body: some View {
        Menu {
            Picker(title, selection: $selection) {
                ForEach(options, id: \.self) { option in
                    Text(label(option)).tag(option)
                }
            }
            .pickerStyle(.inline)
        } label: {
            HStack(spacing: 6) {
                Text(label(selection)).lineLimit(1)
                Image(systemName: "chevron.up.chevron.down")
                    .font(.caption2.weight(.semibold))
                    .foregroundStyle(.secondary)
            }
            .font(.caption.weight(.medium))
            .padding(.horizontal, 9)
            .padding(.vertical, 6)
            .modifier(GlassSurface(interactive: true))
        }
        .menuStyle(.borderlessButton)
        .menuIndicator(.hidden)
        .fixedSize()
        .accessibilityLabel(title)
        .accessibilityValue(label(selection))
    }
}
