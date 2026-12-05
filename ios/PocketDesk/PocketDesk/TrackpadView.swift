import SwiftUI
import UIKit

struct TrackpadSurfaceView: UIViewRepresentable {
    var sensitivity: Double
    var onMove: (Double, Double) -> Void
    var onClick: (String, String) -> Void
    var onScroll: (Double, Double) -> Void

    func makeCoordinator() -> Coordinator {
        Coordinator(parent: self)
    }

    func makeUIView(context: Context) -> UIView {
        let view = UIView()
        view.backgroundColor = UIColor(red: 0.043, green: 0.051, blue: 0.063, alpha: 1.0)
        view.layer.cornerRadius = 14
        view.layer.borderWidth = 1
        view.layer.borderColor = UIColor.white.withAlphaComponent(0.08).cgColor
        view.isMultipleTouchEnabled = true

        let pan1 = UIPanGestureRecognizer(target: context.coordinator, action: #selector(Coordinator.handlePan1(_:)))
        pan1.minimumNumberOfTouches = 1
        pan1.maximumNumberOfTouches = 1

        let pan2 = UIPanGestureRecognizer(target: context.coordinator, action: #selector(Coordinator.handlePan2(_:)))
        pan2.minimumNumberOfTouches = 2
        pan2.maximumNumberOfTouches = 2

        let tap1 = UITapGestureRecognizer(target: context.coordinator, action: #selector(Coordinator.handleTap1(_:)))
        tap1.numberOfTouchesRequired = 1

        let tap2 = UITapGestureRecognizer(target: context.coordinator, action: #selector(Coordinator.handleTap2(_:)))
        tap2.numberOfTouchesRequired = 2

        let dblTap = UITapGestureRecognizer(target: context.coordinator, action: #selector(Coordinator.handleDblTap(_:)))
        dblTap.numberOfTapsRequired = 2
        tap1.require(toFail: dblTap)

        // Press-and-hold, then drag: holds the left button down to drag windows / select text.
        let hold = UILongPressGestureRecognizer(target: context.coordinator, action: #selector(Coordinator.handleHoldDrag(_:)))
        hold.minimumPressDuration = 0.35
        hold.numberOfTouchesRequired = 1
        hold.allowableMovement = 10
        pan1.require(toFail: hold)
        view.addGestureRecognizer(hold)

        view.addGestureRecognizer(pan1)
        view.addGestureRecognizer(pan2)
        view.addGestureRecognizer(tap1)
        view.addGestureRecognizer(tap2)
        view.addGestureRecognizer(dblTap)

        let label = UILabel()
        label.text = "Drag to move · Tap click · Hold then drag to drag · Two-finger scroll / right-click"
        label.font = .systemFont(ofSize: 12)
        label.textColor = UIColor.white.withAlphaComponent(0.35)
        label.textAlignment = .center
        label.numberOfLines = 0
        label.translatesAutoresizingMaskIntoConstraints = false
        view.addSubview(label)
        NSLayoutConstraint.activate([
            label.centerXAnchor.constraint(equalTo: view.centerXAnchor),
            label.centerYAnchor.constraint(equalTo: view.centerYAnchor),
            label.leadingAnchor.constraint(greaterThanOrEqualTo: view.leadingAnchor, constant: 16),
            label.trailingAnchor.constraint(lessThanOrEqualTo: view.trailingAnchor, constant: -16),
        ])

        return view
    }

    func updateUIView(_ uiView: UIView, context: Context) {
        context.coordinator.parent = self
    }

    final class Coordinator: NSObject {
        var parent: TrackpadSurfaceView
        private var lastPan1: CGPoint = .zero
        private var lastPan2: CGPoint = .zero
        private var lastHold: CGPoint = .zero
        private var isDragging = false
        private let haptic = UIImpactFeedbackGenerator(style: .medium)

        init(parent: TrackpadSurfaceView) {
            self.parent = parent
        }

        @objc func handlePan1(_ g: UIPanGestureRecognizer) {
            let pt = g.translation(in: g.view)
            if g.state == .began {
                lastPan1 = pt
                return
            }
            let dx = Double(pt.x - lastPan1.x)
            let dy = Double(pt.y - lastPan1.y)
            lastPan1 = pt
            let step = hypot(dx, dy)
            let accel = 1.0 + min(1.6, step * 0.045)
            let mult = parent.sensitivity * accel
            if dx != 0 || dy != 0 {
                parent.onMove(dx * mult, dy * mult)
            }
        }

        @objc func handleHoldDrag(_ g: UILongPressGestureRecognizer) {
            let pt = g.location(in: g.view)
            switch g.state {
            case .began:
                lastHold = pt
                isDragging = true
                haptic.impactOccurred()
                parent.onClick("left", "down")
            case .changed:
                guard isDragging else { return }
                let dx = Double(pt.x - lastHold.x)
                let dy = Double(pt.y - lastHold.y)
                lastHold = pt
                if dx != 0 || dy != 0 {
                    parent.onMove(dx * parent.sensitivity, dy * parent.sensitivity)
                }
            case .ended, .cancelled, .failed:
                if isDragging {
                    isDragging = false
                    parent.onClick("left", "up")
                }
            default:
                break
            }
        }

        @objc func handlePan2(_ g: UIPanGestureRecognizer) {
            let pt = g.translation(in: g.view)
            if g.state == .began {
                lastPan2 = pt
                return
            }
            let dx = Double(pt.x - lastPan2.x)
            let dy = Double(pt.y - lastPan2.y)
            lastPan2 = pt
            parent.onScroll(-dx * 0.045, -dy * 0.045)
        }

        @objc func handleTap1(_ g: UITapGestureRecognizer) {
            if g.state == .ended {
                parent.onClick("left", "click")
            }
        }

        @objc func handleDblTap(_ g: UITapGestureRecognizer) {
            if g.state == .ended {
                parent.onClick("left", "dblclick")
            }
        }

        @objc func handleTap2(_ g: UITapGestureRecognizer) {
            if g.state == .ended {
                parent.onClick("right", "click")
            }
        }
    }
}

struct HiddenKeyField: UIViewRepresentable {
    @Binding var isFocused: Bool
    var onText: (String) -> Void
    var onBackspace: () -> Void
    var onSpecialKey: (String) -> Void

    func makeCoordinator() -> Coordinator {
        Coordinator(parent: self)
    }

    func makeUIView(context: Context) -> SentinelTextField {
        let tf = SentinelTextField()
        tf.backgroundColor = .clear
        tf.textColor = .clear
        tf.tintColor = .clear
        tf.autocorrectionType = .no
        tf.autocapitalizationType = .none
        tf.spellCheckingType = .no
        tf.returnKeyType = .default
        tf.text = " "
        tf.delegate = context.coordinator
        let coordinator = context.coordinator
        tf.onBackspaceEmpty = {
            coordinator.parent.onBackspace()
        }
        return tf
    }

    func updateUIView(_ uiView: SentinelTextField, context: Context) {
        context.coordinator.parent = self
        if isFocused && !uiView.isFirstResponder {
            DispatchQueue.main.async {
                uiView.becomeFirstResponder()
            }
        } else if !isFocused && uiView.isFirstResponder {
            DispatchQueue.main.async {
                uiView.resignFirstResponder()
            }
        }
    }

    final class SentinelTextField: UITextField {
        var onBackspaceEmpty: (() -> Void)?

        override func deleteBackward() {
            if (text ?? "").isEmpty || text == " " {
                onBackspaceEmpty?()
                text = " "
                return
            }
            super.deleteBackward()
        }
    }

    final class Coordinator: NSObject, UITextFieldDelegate {
        var parent: HiddenKeyField

        init(parent: HiddenKeyField) {
            self.parent = parent
        }

        func textField(
            _ textField: UITextField,
            shouldChangeCharactersIn range: NSRange,
            replacementString string: String
        ) -> Bool {
            if string == "\n" {
                parent.onSpecialKey("Enter")
                return false
            }
            if string.isEmpty {
                parent.onBackspace()
                return false
            }
            parent.onText(string)
            textField.text = " "
            return false
        }
    }
}
