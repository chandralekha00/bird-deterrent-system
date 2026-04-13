from ultralytics import YOLO
import cv2
import time
import sys
import serial
import serial.tools.list_ports
import tkinter as tk
from tkinter import ttk, messagebox


# ─────────────────────────── Configuration ────────────────────────────────────
MODEL_PATH      = "model/best.pt"
CONF_THRESHOLD  = 0.65
MIN_BOX_AREA    = 3000
BAUD_RATE       = 9600
SIGNAL_INTERVAL = 5       # seconds between serial signals
INIT_H_ANGLE    = 90      # servo home position – horizontal
INIT_V_ANGLE    = 90      # servo home position – vertical
# ──────────────────────────────────────────────────────────────────────────────


# ─────────────────────── Port-selection UI ────────────────────────────────────
def select_port_ui():
    """
    Show a small tkinter window with a dropdown of available serial ports.
    Returns the selected port string, or None if the user clicks Skip.
    """
    ports = [p.device for p in serial.tools.list_ports.comports()]

    result = {"port": None}

    root = tk.Tk()
    root.title("Arduino Port Selection")
    root.resizable(False, False)
    root.eval("tk::PlaceWindow . center")   # centre on screen

    # ── header ──────────────────────────────────────────────────────────────
    tk.Label(
        root, text="AI Bird Detection", font=("Helvetica", 14, "bold"),
        pady=8
    ).pack()
    tk.Label(
        root, text="Select the serial port for the Arduino Nano:",
        font=("Helvetica", 10), padx=20
    ).pack()

    # ── port dropdown ────────────────────────────────────────────────────────
    frame = tk.Frame(root, padx=20, pady=10)
    frame.pack()

    if ports:
        port_var = tk.StringVar(value=ports[0])
        combo = ttk.Combobox(
            frame, textvariable=port_var,
            values=ports, state="readonly", width=30
        )
        combo.pack()
    else:
        port_var = None
        tk.Label(
            frame, text="No serial ports found.",
            fg="red", font=("Helvetica", 10)
        ).pack()

    # ── status label (shown while connecting) ───────────────────────────────
    status_var = tk.StringVar(value="")
    status_lbl = tk.Label(root, textvariable=status_var, fg="blue",
                          font=("Helvetica", 9), pady=2)
    status_lbl.pack()

    # ── buttons ──────────────────────────────────────────────────────────────
    btn_frame = tk.Frame(root, padx=20, pady=10)
    btn_frame.pack()

    def on_connect():
        if port_var is None:
            messagebox.showwarning("No Ports", "No serial ports available.")
            return
        status_var.set(f"Connecting to {port_var.get()} …  (baud {BAUD_RATE})")
        root.update()
        result["port"] = port_var.get()
        root.destroy()

    def on_skip():
        result["port"] = None
        root.destroy()

    tk.Button(
        btn_frame, text="Connect", command=on_connect,
        bg="#2196F3", fg="white", font=("Helvetica", 10, "bold"),
        width=12, relief="flat", padx=4, pady=4
    ).grid(row=0, column=0, padx=6)

    tk.Button(
        btn_frame, text="Skip (no serial)", command=on_skip,
        font=("Helvetica", 10), width=14, relief="flat", padx=4, pady=4
    ).grid(row=0, column=1, padx=6)

    # keep window on top and wait
    root.lift()
    root.attributes("-topmost", True)
    root.mainloop()

    return result["port"]
# ──────────────────────────────────────────────────────────────────────────────


# ─────────────────────── Serial helpers ───────────────────────────────────────
def open_serial(port):
    """Open the serial port at BAUD_RATE and return the Serial object, or None."""
    try:
        ser = serial.Serial(port, BAUD_RATE, timeout=1)
        time.sleep(2)          # allow the Arduino to finish resetting
        print(f"[Serial] Connected to {port} at {BAUD_RATE} baud.")
        return ser
    except serial.SerialException as e:
        print(f"[Serial] Could not open {port}: {e}")
        return None


def send_signal(ser, h_angle, v_angle):
    """Format and send  H-<angle>#V-<angle>  over serial."""
    if ser is None or not ser.is_open:
        return
    command = f"H-{h_angle}#V-{v_angle}\n"
    ser.write(command.encode())
    print(f"[Serial] >> {command.strip()}")
# ──────────────────────────────────────────────────────────────────────────────


# ─────────────────────── Angle mapping ────────────────────────────────────────
def pixel_to_angle(pixel_pos, total_pixels):
    """Map a pixel coordinate linearly to 0-180 degrees, clamped."""
    angle = int((pixel_pos / total_pixels) * 180)
    return max(0, min(180, angle))
# ──────────────────────────────────────────────────────────────────────────────


# ─────────────────────── Serial setup ─────────────────────────────────────────
if __name__ == "__main__":

    # ─────────────────────── Serial setup ─────────────────────────────────────
    selected_port = select_port_ui()

    ser = None
    if selected_port:
        ser = open_serial(selected_port)
        if ser:
            send_signal(ser, INIT_H_ANGLE, INIT_V_ANGLE)   # move to home position
    else:
        print("[Serial] Running without Arduino.")
    # ──────────────────────────────────────────────────────────────────────────


    # ─────────────────────── Model & camera ───────────────────────────────────
    model = YOLO(MODEL_PATH)
    print("Classes:", model.names)

    cap = cv2.VideoCapture(0)
    if not cap.isOpened():
        print("Camera not detected")
        if ser:
            ser.close()
        sys.exit(1)

    frame_width  = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    frame_height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    print(f"Camera started ({frame_width}x{frame_height}). Press Q to quit.")
    # ──────────────────────────────────────────────────────────────────────────


    # ─────────────────────── Main loop ────────────────────────────────────────
    last_signal_time = None        # None means no signal sent yet
    last_h, last_v   = INIT_H_ANGLE, INIT_V_ANGLE   # display last sent angles

    while True:
        ret, frame = cap.read()
        if not ret:
            print("Failed to grab frame")
            break

        results = model(frame, conf=CONF_THRESHOLD, verbose=False)

        bird_detected = False
        bird_cx = bird_cy = None

        for r in results:
            if r.boxes is None:
                continue

            for box in r.boxes:
                cls  = int(box.cls.item())
                name = model.names[cls]
                conf = float(box.conf.item())

                x1, y1, x2, y2 = map(int, box.xyxy[0])

                box_width  = x2 - x1
                box_height = y2 - y1
                box_area   = box_width * box_height

                if box_area < MIN_BOX_AREA:
                    continue

                cv2.rectangle(frame, (x1, y1), (x2, y2), (0, 255, 0), 2)
                cv2.putText(
                    frame,
                    f"{name} {conf:.2f}",
                    (x1, y1 - 10),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.7,
                    (0, 255, 0),
                    2
                )

                if name.lower() == "bird":
                    bird_detected = True
                    # Use the last detected bird box center
                    bird_cx = (x1 + x2) // 2
                    bird_cy = (y1 + y2) // 2
                    # Mark center of bounding box
                    cv2.circle(frame, (bird_cx, bird_cy), 6, (0, 0, 255), -1)

        # ── Bird detected: maybe send a serial signal ──────────────────────
        if bird_detected and bird_cx is not None:
            cv2.putText(
                frame, "BIRD DETECTED",
                (20, 40), cv2.FONT_HERSHEY_SIMPLEX, 1, (0, 0, 255), 3
            )
            print("Bird Detected")

            now = time.time()
            if last_signal_time is None or (now - last_signal_time >= SIGNAL_INTERVAL):
                last_h = pixel_to_angle(bird_cx, frame_width)
                last_v = pixel_to_angle(bird_cy, frame_height)
                send_signal(ser, last_h, last_v)
                last_signal_time = now

        # ── Always show last sent angles on-screen ─────────────────────────
        if ser is not None:
            label = f"Servo  H:{last_h}  V:{last_v}"
            cv2.putText(
                frame, label,
                (20, frame_height - 20),
                cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 165, 0), 2
            )

            # Countdown until next allowed signal
            if last_signal_time is not None:
                elapsed   = time.time() - last_signal_time
                remaining = max(0.0, SIGNAL_INTERVAL - elapsed)
                cv2.putText(
                    frame, f"Next signal in: {remaining:.1f}s",
                    (20, frame_height - 50),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, (200, 200, 0), 2
                )

        cv2.imshow("AI Bird Detection", frame)

        if cv2.waitKey(1) & 0xFF == ord('q'):
            break
    # ────────────────────────────────────────────────────────────────────────

    cap.release()
    cv2.destroyAllWindows()

    if ser and ser.is_open:
        ser.close()
        print("[Serial] Connection closed.")
