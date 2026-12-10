import SwiftUI

// MARK: - Unified Liquid Glass Design & Motion Tokens

enum GlassTokens {
    static let cardRadius: CGFloat = 14
    static let innerRadius: CGFloat = 10
    static let smallRadius: CGFloat = 8

    static let snappySpring = Animation.spring(response: 0.26, dampingFraction: 0.82)
    static let morphSpring = Animation.spring(response: 0.36, dampingFraction: 0.84)
    static let smoothSpring = Animation.spring(response: 0.30, dampingFraction: 0.88)

    static func animation(_ base: Animation, reduceMotion: Bool) -> Animation? {
        reduceMotion ? nil : base
    }
}

enum LiquidGlassTransitionKind {
    case matchedGeometry
    case materialize
    case identity
}

enum LiquidGlassButtonVariant {
    case regular
    case prominent
    case destructive
}

// MARK: - Native Liquid Glass Surface (macOS 26+ with macOS 14/15 Material Fallback)

struct GlassSurface<S: InsettableShape>: ViewModifier {
    let shape: S
    var interactive: Bool = false
    var tint: Color? = nil
    var clear: Bool = false

    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency
    @Environment(\.colorScheme) private var colorScheme

    @ViewBuilder
    func body(content: Content) -> some View {
        if reduceTransparency {
            content
                .background(
                    ZStack {
                        shape.fill(Color(nsColor: .controlBackgroundColor))
                        if let tint {
                            shape.fill(tint.opacity(0.18))
                        }
                    }
                )
                .overlay {
                    shape.strokeBorder(
                        (tint ?? Color.primary).opacity(colorScheme == .dark ? 0.28 : 0.18),
                        lineWidth: 1
                    )
                    .allowsHitTesting(false)
                }
        } else {
            #if compiler(>=6.2)
            if #available(macOS 26.0, *) {
                let baseGlass: Glass = clear ? .clear : .regular
                let tintedGlass = tint.map { baseGlass.tint($0) } ?? baseGlass
                content.glassEffect(tintedGlass.interactive(interactive), in: shape)
            } else {
                fallback(content)
            }
            #else
            fallback(content)
            #endif
        }
    }

    private func fallback(_ content: Content) -> some View {
        let topRim = colorScheme == .dark ? Color.white.opacity(0.28) : Color.white.opacity(0.72)
        let bottomRim = colorScheme == .dark ? Color.white.opacity(0.06) : Color.primary.opacity(0.12)
        return content
            .background {
                ZStack {
                    shape.fill(clear ? .ultraThinMaterial : .regularMaterial)
                    if let tint {
                        shape.fill(tint.opacity(colorScheme == .dark ? 0.20 : 0.14))
                    }
                }
            }
            .overlay {
                shape.strokeBorder(
                    LinearGradient(
                        colors: [topRim, bottomRim],
                        startPoint: .topLeading,
                        endPoint: .bottomTrailing
                    ),
                    lineWidth: 1
                )
                .allowsHitTesting(false)
            }
            .shadow(
                color: Color.black.opacity(colorScheme == .dark ? 0.28 : 0.07),
                radius: interactive ? 6 : 4,
                y: 2
            )
    }
}

// MARK: - Glass Container & Morphing / Scroll Modifiers

struct GlassContainer<Content: View>: View {
    let spacing: CGFloat
    @ViewBuilder let content: () -> Content
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency

    init(spacing: CGFloat = 10, @ViewBuilder content: @escaping () -> Content) {
        self.spacing = spacing
        self.content = content
    }

    @ViewBuilder
    var body: some View {
        if !reduceTransparency {
            #if compiler(>=6.2)
            if #available(macOS 26.0, *) {
                GlassEffectContainer(spacing: spacing) {
                    content()
                }
            } else {
                content()
            }
            #else
            content()
            #endif
        } else {
            content()
        }
    }
}

extension View {
    func liquidGlass<S: InsettableShape>(
        in shape: S = Capsule(),
        interactive: Bool = false,
        tint: Color? = nil,
        clear: Bool = false
    ) -> some View {
        modifier(GlassSurface(shape: shape, interactive: interactive, tint: tint, clear: clear))
    }

    @ViewBuilder
    func liquidGlassID<ID: Hashable & Sendable>(_ id: ID, in namespace: Namespace.ID) -> some View {
        #if compiler(>=6.2)
        if #available(macOS 26.0, *) {
            self.glassEffectID(id, in: namespace)
        } else {
            self
        }
        #else
        self
        #endif
    }

    @ViewBuilder
    func liquidGlassUnion<ID: Hashable & Sendable>(id: ID, namespace: Namespace.ID) -> some View {
        #if compiler(>=6.2)
        if #available(macOS 26.0, *) {
            self.glassEffectUnion(id: id, namespace: namespace)
        } else {
            self
        }
        #else
        self
        #endif
    }

    @ViewBuilder
    func liquidGlassTransition(_ transition: LiquidGlassTransitionKind) -> some View {
        #if compiler(>=6.2)
        if #available(macOS 26.0, *) {
            switch transition {
            case .matchedGeometry:
                self.glassEffectTransition(.matchedGeometry)
            case .materialize:
                self.glassEffectTransition(.materialize)
            case .identity:
                self.glassEffectTransition(.identity)
            }
        } else {
            self
        }
        #else
        self
        #endif
    }

    @ViewBuilder
    func liquidScrollEdgeEffect() -> some View {
        #if compiler(>=6.2)
        if #available(macOS 26.0, *) {
            self.scrollEdgeEffectStyle(.soft, for: .all)
        } else {
            self
        }
        #else
        self
        #endif
    }

    func liquidGlassButton(_ variant: LiquidGlassButtonVariant = .regular, tint: Color? = nil) -> some View {
        modifier(LiquidGlassButtonModifier(variant: variant, tint: tint))
    }

    func surfaceCard(cornerRadius: CGFloat = GlassTokens.cardRadius, padding: CGFloat? = nil) -> some View {
        modifier(SurfaceCardModifier(cornerRadius: cornerRadius, padding: padding))
    }
}

// MARK: - Native Glass Button Modifier & Tactile Control Style

private struct LiquidGlassButtonModifier: ViewModifier {
    let variant: LiquidGlassButtonVariant
    let tint: Color?

    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency

    @ViewBuilder
    func body(content: Content) -> some View {
        if reduceTransparency {
            fallbackButton(content)
        } else {
            #if compiler(>=6.2)
            if #available(macOS 26.0, *) {
                switch variant {
                case .regular:
                    if let tint {
                        content.buttonStyle(.glass).tint(tint)
                    } else {
                        content.buttonStyle(.glass)
                    }
                case .prominent:
                    content.buttonStyle(.glassProminent).tint(tint ?? .accentColor)
                case .destructive:
                    content.buttonStyle(.glassProminent).tint(tint ?? Color(nsColor: .systemRed))
                }
            } else {
                fallbackButton(content)
            }
            #else
            fallbackButton(content)
            #endif
        }
    }

    @ViewBuilder
    private func fallbackButton(_ content: Content) -> some View {
        switch variant {
        case .regular:
            if let tint {
                content.buttonStyle(.bordered).tint(tint)
            } else {
                content.buttonStyle(.bordered)
            }
        case .prominent:
            content.buttonStyle(.borderedProminent).tint(tint ?? .accentColor)
        case .destructive:
            content.buttonStyle(.borderedProminent).tint(tint ?? Color(nsColor: .systemRed))
        }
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
                .brightness(enabled && hovering ? 0.03 : 0)
                .opacity(enabled ? 1 : 0.5)
                .scaleEffect(enabled && configuration.isPressed && !reduceMotion ? 0.96 : 1)
                .animation(GlassTokens.animation(GlassTokens.snappySpring, reduceMotion: reduceMotion), value: configuration.isPressed)
                .animation(GlassTokens.animation(.easeOut(duration: 0.14), reduceMotion: reduceMotion), value: hovering)
                .onHover { hovering = $0 }
        }
    }
}

// MARK: - Traveling Lens Segmented Control

struct GlassSegmentedControl<Value: Hashable>: View {
    let title: String
    @Binding var selection: Value
    let options: [Value]
    let label: (Value) -> String
    var symbol: ((Value) -> String?)? = nil

    @Namespace private var indicator
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency
    @Environment(\.colorScheme) private var colorScheme

    var body: some View {
        GlassContainer(spacing: 4) {
            HStack(spacing: 2) {
                ForEach(options, id: \.self) { option in
                    let selected = selection == option
                    segmentButton(option: option, selected: selected)
                }
            }
            .padding(3)
            .background {
                Capsule()
                    .fill(trackFillColor)
                    .overlay {
                        Capsule()
                            .strokeBorder(
                                Color.primary.opacity(colorScheme == .dark ? 0.18 : 0.10),
                                lineWidth: 1
                            )
                            .allowsHitTesting(false)
                    }
            }
        }
        .animation(GlassTokens.animation(GlassTokens.morphSpring, reduceMotion: reduceMotion), value: selection)
        .onMoveCommand { direction in
            guard let current = options.firstIndex(of: selection) else { return }
            withAnimation(GlassTokens.animation(GlassTokens.morphSpring, reduceMotion: reduceMotion)) {
                switch direction {
                case .left where current > 0:
                    selection = options[current - 1]
                case .right where current + 1 < options.count:
                    selection = options[current + 1]
                default:
                    break
                }
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityLabel(title)
    }

    @ViewBuilder
    private func segmentButton(option: Value, selected: Bool) -> some View {
        let fgColor = selected
            ? (colorScheme == .dark ? Color.white : Color.black)
            : Color.primary.opacity(0.76)

        let labelContent = HStack(spacing: 4) {
            if let sym = symbol?(option) {
                Image(systemName: sym)
                    .font(.caption2.weight(selected ? .semibold : .regular))
            }
            Text(label(option))
                .font(.caption.weight(selected ? .semibold : .medium))
                .lineLimit(1)
        }
        .padding(.horizontal, 10)
        .frame(maxWidth: .infinity, minHeight: 28)
        .foregroundStyle(fgColor)
        .contentShape(Capsule())

        Button {
            withAnimation(GlassTokens.animation(GlassTokens.morphSpring, reduceMotion: reduceMotion)) {
                selection = option
            }
        } label: {
            #if compiler(>=6.2)
            if #available(macOS 26.0, *), !reduceTransparency {
                if selected {
                    labelContent
                        .glassEffect(.regular.tint(Color.accentColor.opacity(colorScheme == .dark ? 0.30 : 0.14)).interactive(true), in: Capsule())
                        .glassEffectID("selected-lens", in: indicator)
                } else {
                    labelContent
                }
            } else {
                labelContent
            }
            #else
            labelContent
            #endif
        }
        .buttonStyle(GlassControlButtonStyle())
        .background {
            if selected {
                #if compiler(>=6.2)
                if #available(macOS 26.0, *), !reduceTransparency {
                    EmptyView()
                } else {
                    fallbackIndicator
                }
                #else
                fallbackIndicator
                #endif
            }
        }
        .accessibilityAddTraits(selected ? .isSelected : [])
    }

    private var trackFillColor: Color {
        if reduceTransparency {
            return Color(nsColor: .controlBackgroundColor)
        }
        return Color.primary.opacity(colorScheme == .dark ? 0.14 : 0.075)
    }

    private var fallbackIndicator: some View {
        Capsule()
            .fill(
                reduceTransparency
                    ? Color(nsColor: .selectedControlColor)
                    : (colorScheme == .dark ? Color.white.opacity(0.18) : Color.white)
            )
            .overlay {
                Capsule()
                    .strokeBorder(
                        colorScheme == .dark ? Color.white.opacity(0.24) : Color.black.opacity(0.10),
                        lineWidth: 1
                    )
            }
            .shadow(
                color: Color.black.opacity(colorScheme == .dark ? 0.24 : 0.08),
                radius: 3,
                y: 1
            )
            .matchedGeometryEffect(id: "selected", in: indicator)
            .allowsHitTesting(false)
    }
}

// MARK: - Interactive Glass Select

struct GlassSelect<Value: Hashable>: View {
    let title: String
    @Binding var selection: Value
    let options: [Value]
    let label: (Value) -> String
    var symbol: String? = nil
    var minWidth: CGFloat? = nil

    var body: some View {
        Menu {
            Picker(title, selection: $selection) {
                ForEach(options, id: \.self) { option in
                    Text(label(option)).tag(option)
                }
            }
            .pickerStyle(.inline)
        } label: {
            HStack(spacing: 5) {
                if let symbol {
                    Image(systemName: symbol)
                        .font(.caption2.weight(.medium))
                        .foregroundStyle(.secondary)
                }
                Text(label(selection))
                    .font(.caption.weight(.medium))
                    .foregroundStyle(.primary)
                    .lineLimit(1)
            }
            .frame(minWidth: minWidth)
        }
        .menuStyle(.button)
        .menuIndicator(.visible)
        .liquidGlassButton(.regular)
        .controlSize(.regular)
        .fixedSize()
        .accessibilityLabel(title)
        .accessibilityValue(label(selection))
    }
}

// MARK: - Glass Search Field with Budding Clear Droplet

struct GlassSearchField: View {
    let prompt: String
    @Binding var text: String
    var width: CGFloat = 200

    @Namespace private var searchNS
    @FocusState private var isFocused: Bool
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.colorScheme) private var colorScheme

    var body: some View {
        GlassContainer(spacing: 6) {
            HStack(spacing: 6) {
                HStack(spacing: 6) {
                    Image(systemName: "magnifyingglass")
                        .font(.caption)
                        .foregroundStyle(isFocused ? Color.accentColor : .secondary)
                    TextField(prompt, text: $text)
                        .textFieldStyle(.plain)
                        .font(.caption)
                        .foregroundStyle(.primary)
                        .focused($isFocused)
                }
                .padding(.horizontal, 10)
                .frame(width: width, height: 28)
                .liquidGlass(
                    in: Capsule(),
                    interactive: true,
                    tint: isFocused ? Color.accentColor.opacity(0.12) : nil
                )
                .overlay {
                    Capsule()
                        .strokeBorder(
                            isFocused
                                ? Color.accentColor.opacity(0.45)
                                : Color.primary.opacity(colorScheme == .dark ? 0.18 : 0.11),
                            lineWidth: 1
                        )
                        .allowsHitTesting(false)
                }
                .liquidGlassID("field", in: searchNS)

                if !text.isEmpty {
                    Button {
                        withAnimation(GlassTokens.animation(GlassTokens.morphSpring, reduceMotion: reduceMotion)) {
                            text = ""
                        }
                    } label: {
                        Image(systemName: "xmark")
                            .font(.caption2.weight(.semibold))
                            .foregroundStyle(.primary)
                            .frame(width: 26, height: 26)
                            .contentShape(Circle())
                    }
                    .buttonStyle(GlassControlButtonStyle())
                    .liquidGlass(in: Circle(), interactive: true)
                    .overlay {
                        Circle()
                            .strokeBorder(Color.primary.opacity(colorScheme == .dark ? 0.18 : 0.10), lineWidth: 1)
                            .allowsHitTesting(false)
                    }
                    .liquidGlassID("clear", in: searchNS)
                    .liquidGlassTransition(.matchedGeometry)
                    .help("清除搜索关键词")
                    .accessibilityLabel("清除搜索")
                }
            }
            .animation(GlassTokens.animation(GlassTokens.morphSpring, reduceMotion: reduceMotion), value: text.isEmpty)
        }
    }
}

// MARK: - Glass Chip Toggle (Preserves Native Toggle Semantics)

struct GlassChipToggle: View {
    let title: String
    var systemImage: String? = nil
    @Binding var isOn: Bool

    var body: some View {
        Toggle(isOn: $isOn) {
            HStack(spacing: 5) {
                if let systemImage {
                    Image(systemName: systemImage)
                        .font(.caption2.weight(.semibold))
                }
                Text(title)
                    .font(.caption.weight(.medium))
                    .lineLimit(1)
            }
        }
        .toggleStyle(GlassChipToggleStyle())
    }
}

private struct GlassChipToggleStyle: ToggleStyle {
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.colorScheme) private var colorScheme
    @State private var hovering = false

    func makeBody(configuration: Configuration) -> some View {
        Button {
            withAnimation(GlassTokens.animation(GlassTokens.snappySpring, reduceMotion: reduceMotion)) {
                configuration.isOn.toggle()
            }
        } label: {
            HStack(spacing: 5) {
                Image(systemName: configuration.isOn ? "checkmark.circle.fill" : "circle")
                    .font(.caption2.weight(.semibold))
                    .foregroundStyle(configuration.isOn ? Color.accentColor : Color.primary.opacity(0.65))
                    .contentTransition(.symbolEffect(.replace))
                configuration.label
                    .foregroundStyle(configuration.isOn ? Color.primary : Color.primary.opacity(0.80))
            }
            .padding(.horizontal, 10)
            .frame(minHeight: 28)
            .liquidGlass(
                in: Capsule(),
                interactive: true,
                tint: configuration.isOn ? Color.accentColor.opacity(0.15) : nil
            )
            .overlay {
                Capsule()
                    .strokeBorder(
                        configuration.isOn
                            ? Color.accentColor.opacity(0.28)
                            : Color.primary.opacity(colorScheme == .dark ? 0.16 : 0.10),
                        lineWidth: 1
                    )
                    .allowsHitTesting(false)
            }
        }
        .buttonStyle(GlassControlButtonStyle())
        .scaleEffect(hovering && !reduceMotion ? 1.01 : 1.0)
        .animation(GlassTokens.animation(GlassTokens.snappySpring, reduceMotion: reduceMotion), value: configuration.isOn)
        .onHover { hovering = $0 }
        .accessibilityAddTraits(configuration.isOn ? .isSelected : [])
    }
}

// MARK: - Floating Glass Banner / Toast

struct GlassFloatingBanner: View {
    let message: String
    let isError: Bool
    let onDismiss: () -> Void

    @Environment(\.colorScheme) private var colorScheme

    var body: some View {
        HStack(spacing: 10) {
            Image(systemName: isError ? "exclamationmark.triangle.fill" : "checkmark.circle.fill")
                .font(.callout.weight(.semibold))
                .foregroundStyle(isError ? Color(nsColor: .systemRed) : Color(nsColor: .systemGreen))
            Text(message)
                .font(.callout.weight(.medium))
                .lineLimit(2)
                .foregroundStyle(.primary)
            Spacer(minLength: 8)
            Button(action: onDismiss) {
                Image(systemName: "xmark")
                    .font(.caption2.weight(.semibold))
                    .foregroundStyle(.primary)
                    .frame(width: 24, height: 24)
                    .background(Color.primary.opacity(0.10), in: Circle())
                    .contentShape(Circle())
            }
            .buttonStyle(GlassControlButtonStyle())
            .accessibilityLabel("关闭提示")
        }
        .padding(.leading, 14)
        .padding(.trailing, 8)
        .padding(.vertical, 8)
        .frame(maxWidth: 680)
        .liquidGlass(
            in: Capsule(),
            tint: (isError ? Color(nsColor: .systemRed) : Color(nsColor: .systemGreen)).opacity(0.14)
        )
        .overlay {
            Capsule()
                .strokeBorder(Color.primary.opacity(colorScheme == .dark ? 0.18 : 0.10), lineWidth: 1)
                .allowsHitTesting(false)
        }
        .padding(.horizontal, 20)
        .padding(.top, 10)
        .shadow(color: Color.black.opacity(0.12), radius: 14, y: 6)
    }
}

// MARK: - Content Surface Card & Interactive Card Button

private struct SurfaceCardModifier: ViewModifier {
    let cornerRadius: CGFloat
    let padding: CGFloat?

    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency

    func body(content: Content) -> some View {
        let shape = RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
        let borderOpacity = colorScheme == .dark ? 0.14 : 0.08
        let highlightOpacity = colorScheme == .dark ? 0.10 : 0.45

        Group {
            if let padding {
                content.padding(padding)
            } else {
                content
            }
        }
        .background {
            if reduceTransparency {
                shape.fill(Color(nsColor: .controlBackgroundColor))
            } else {
                shape.fill(Color(nsColor: .controlBackgroundColor).opacity(colorScheme == .dark ? 0.88 : 0.94))
            }
        }
        .overlay {
            shape.strokeBorder(
                LinearGradient(
                    colors: [
                        Color.white.opacity(highlightOpacity),
                        Color.primary.opacity(borderOpacity),
                    ],
                    startPoint: .topLeading,
                    endPoint: .bottomTrailing
                ),
                lineWidth: 1
            )
            .allowsHitTesting(false)
        }
        .shadow(
            color: Color.black.opacity(colorScheme == .dark ? 0.22 : 0.04),
            radius: 6,
            y: 2
        )
    }
}

struct InteractiveCardButtonStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        InteractiveCardBody(configuration: configuration)
    }

    private struct InteractiveCardBody: View {
        let configuration: Configuration
        @Environment(\.accessibilityReduceMotion) private var reduceMotion
        @Environment(\.colorScheme) private var colorScheme
        @State private var hovering = false

        var body: some View {
            configuration.label
                .overlay {
                    RoundedRectangle(cornerRadius: GlassTokens.cardRadius, style: .continuous)
                        .strokeBorder(
                            Color.accentColor.opacity(hovering ? (colorScheme == .dark ? 0.45 : 0.35) : 0),
                            lineWidth: 1.2
                        )
                        .allowsHitTesting(false)
                }
                .brightness(hovering ? (colorScheme == .dark ? 0.03 : 0.015) : 0)
                .scaleEffect(configuration.isPressed && !reduceMotion ? 0.985 : (hovering && !reduceMotion ? 1.005 : 1.0))
                .animation(GlassTokens.animation(GlassTokens.snappySpring, reduceMotion: reduceMotion), value: configuration.isPressed)
                .animation(GlassTokens.animation(GlassTokens.snappySpring, reduceMotion: reduceMotion), value: hovering)
                .onHover { hovering = $0 }
        }
    }
}
