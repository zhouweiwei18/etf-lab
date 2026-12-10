import AppKit
import CoreGraphics
import ImageIO
import UniformTypeIdentifiers

enum IconRenderer {
    static func render(to path: String) -> Bool {
        let size = 1024
        guard let ctx = CGContext(
            data: nil,
            width: size,
            height: size,
            bitsPerComponent: 8,
            bytesPerRow: 0,
            space: CGColorSpaceCreateDeviceRGB(),
            bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
        ) else {
            return false
        }

        let cardRect = CGRect(x: 92, y: 92, width: 840, height: 840)
        let cardPath = CGPath(roundedRect: cardRect, cornerWidth: 192, cornerHeight: 192, transform: nil)

        // 背景渐变：深松石绿到墨绿
        ctx.saveGState()
        ctx.addPath(cardPath)
        ctx.clip()
        if let gradient = CGGradient(
            colorsSpace: CGColorSpaceCreateDeviceRGB(),
            colors: [
                CGColor(red: 0.06, green: 0.17, blue: 0.16, alpha: 1),
                CGColor(red: 0.11, green: 0.30, blue: 0.27, alpha: 1),
                CGColor(red: 0.16, green: 0.39, blue: 0.33, alpha: 1),
            ] as CFArray,
            locations: [0.0, 0.55, 1.0]
        ) {
            ctx.drawLinearGradient(
                gradient,
                start: CGPoint(x: 140, y: 110),
                end: CGPoint(x: 880, y: 920),
                options: []
            )
        }

        // 微弱研究坐标网格
        ctx.setStrokeColor(CGColor(red: 1, green: 1, blue: 1, alpha: 0.08))
        ctx.setLineWidth(3)
        for step in [260.0, 420.0, 580.0, 740.0] {
            ctx.move(to: CGPoint(x: 190, y: step))
            ctx.addLine(to: CGPoint(x: 834, y: step))
            ctx.move(to: CGPoint(x: step, y: 200))
            ctx.addLine(to: CGPoint(x: step, y: 824))
        }
        ctx.strokePath()

        // 基准虚线（琥珀金）
        ctx.saveGState()
        ctx.setStrokeColor(CGColor(red: 0.96, green: 0.71, blue: 0.32, alpha: 0.72))
        ctx.setLineWidth(18)
        ctx.setLineCap(.round)
        ctx.setLineDash(phase: 0, lengths: [28, 22])
        ctx.move(to: CGPoint(x: 230, y: 340))
        ctx.addCurve(
            to: CGPoint(x: 785, y: 560),
            control1: CGPoint(x: 420, y: 390),
            control2: CGPoint(x: 590, y: 500)
        )
        ctx.strokePath()
        ctx.restoreGState()

        // 策略收益率曲线下方光晕填充
        let curve = CGMutablePath()
        curve.move(to: CGPoint(x: 225, y: 315))
        curve.addCurve(
            to: CGPoint(x: 495, y: 530),
            control1: CGPoint(x: 330, y: 345),
            control2: CGPoint(x: 400, y: 560)
        )
        curve.addCurve(
            to: CGPoint(x: 792, y: 745),
            control1: CGPoint(x: 585, y: 500),
            control2: CGPoint(x: 690, y: 635)
        )

        let area = curve.mutableCopy()!
        area.addLine(to: CGPoint(x: 792, y: 210))
        area.addLine(to: CGPoint(x: 225, y: 210))
        area.closeSubpath()
        ctx.saveGState()
        ctx.addPath(area)
        ctx.clip()
        if let fillGrad = CGGradient(
            colorsSpace: CGColorSpaceCreateDeviceRGB(),
            colors: [
                CGColor(red: 0.45, green: 0.95, blue: 0.78, alpha: 0.34),
                CGColor(red: 0.45, green: 0.95, blue: 0.78, alpha: 0.02),
            ] as CFArray,
            locations: [0.0, 1.0]
        ) {
            ctx.drawLinearGradient(
                fillGrad,
                start: CGPoint(x: 512, y: 745),
                end: CGPoint(x: 512, y: 210),
                options: []
            )
        }
        ctx.restoreGState()

        // 策略主曲线（高光薄荷绿）
        ctx.setLineCap(.round)
        ctx.setLineJoin(.round)
        ctx.setStrokeColor(CGColor(red: 0.56, green: 0.98, blue: 0.82, alpha: 1))
        ctx.setLineWidth(42)
        ctx.addPath(curve)
        ctx.strokePath()

        // 终点节点圆点
        ctx.setFillColor(CGColor(red: 0.95, green: 1.0, blue: 0.98, alpha: 1))
        ctx.fillEllipse(in: CGRect(x: 764, y: 717, width: 56, height: 56))
        ctx.restoreGState()

        // 内描边高光框
        ctx.setStrokeColor(CGColor(red: 1, green: 1, blue: 1, alpha: 0.22))
        ctx.setLineWidth(6)
        ctx.addPath(cardPath)
        ctx.strokePath()

        guard let cgImage = ctx.makeImage(),
              let destination = CGImageDestinationCreateWithURL(
                URL(fileURLWithPath: path) as CFURL,
                UTType.png.identifier as CFString,
                1,
                nil
              ) else {
            return false
        }
        CGImageDestinationAddImage(destination, cgImage, nil)
        return CGImageDestinationFinalize(destination)
    }
}
