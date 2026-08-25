import sys
from datetime import datetime
from pathlib import Path

try:
    import mido
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import (
        QApplication, QComboBox, QFileDialog, QFormLayout, QGroupBox,
        QHBoxLayout, QLabel, QMainWindow, QMessageBox, QPushButton,
        QPlainTextEdit, QSpinBox, QVBoxLayout, QWidget
    )
except ImportError as exc:
    raise SystemExit(
        "Missing required package: %s" % exc.name
    )

APP_VERSION = "0.2.2"
MODEL_ID = (0x00, 0x00, 0x00, 0x4F)
PATCH_NAME_ADDRESS = (0x10, 0x00, 0x00, 0x00)
PATCH_NAME_LENGTH = 16


def roland_checksum(values):
    return (128 - (sum(int(v) for v in values) % 128)) % 128


def int_to_4x7(value):
    value = int(value)
    if value < 0 or value >= (1 << 28):
        raise ValueError("Value does not fit Roland 4-byte 7-bit field")
    return (
        (value >> 21) & 0x7F,
        (value >> 14) & 0x7F,
        (value >> 7) & 0x7F,
        value & 0x7F,
    )


def build_rq1(device_id_byte, address, size):
    size_bytes = int_to_4x7(size)
    body = (*address, *size_bytes)
    checksum = roland_checksum(body)
    return bytes((0xF0, 0x41, device_id_byte, *MODEL_ID, 0x11, *body, checksum, 0xF7))


def parse_gt1000_dt1(raw):
    raw = bytes(raw)
    if len(raw) < 15:
        raise ValueError("Message too short for GT-1000 DT1")
    if raw[0] != 0xF0 or raw[-1] != 0xF7:
        raise ValueError("Not a complete SysEx message")
    if raw[1] != 0x41:
        raise ValueError("Not a Roland SysEx message")
    if tuple(raw[3:7]) != MODEL_ID:
        raise ValueError("Not a GT-1000/GT-1000CORE model ID")
    if raw[7] != 0x12:
        raise ValueError("Not a DT1 response")
    address = tuple(raw[8:12])
    data = tuple(raw[12:-2])
    checksum = raw[-2]
    expected = roland_checksum((*address, *data))
    if checksum != expected:
        raise ValueError(f"Checksum mismatch: got {checksum:02X}, expected {expected:02X}")
    return raw[2], address, data


def decode_patch_name(data):
    if len(data) != PATCH_NAME_LENGTH:
        raise ValueError(f"Expected {PATCH_NAME_LENGTH} patch-name bytes, got {len(data)}")
    if any(b < 32 or b > 126 for b in data):
        raise ValueError("Patch-name response contains non-printable ASCII")
    return bytes(data).decode("ascii").rstrip()


class TestPilotWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"Shepherd GT-1000 Test Pilot v{APP_VERSION} — READ ONLY")
        self.resize(920, 650)
        self.outport = None
        self.inport = None
        self.log_lines = []
        self.detected_device_id = None
        self.pending_read = False
        self._build_ui()
        self.refresh_ports()

        self.poll_timer = QTimer(self)
        self.poll_timer.timeout.connect(self.poll_midi)
        self.poll_timer.start(40)

    def _build_ui(self):
        root = QWidget()
        layout = QVBoxLayout(root)

        title = QLabel("Shepherd GT-1000 Test Pilot")
        title.setStyleSheet("font-size: 24px; font-weight: 700;")
        layout.addWidget(title)

        safety = QLabel(
            "READ ONLY TEST BUILD. This application sends only Identity Request and RQ1 data-read messages. "
            "It contains no GT-1000 parameter-write control."
        )
        safety.setWordWrap(True)
        safety.setStyleSheet("padding: 10px; font-weight: 600; border: 1px solid #888; border-radius: 5px;")
        layout.addWidget(safety)

        connection = QGroupBox("1. Connect the GT-1000")
        form = QFormLayout(connection)
        self.output_combo = QComboBox()
        self.input_combo = QComboBox()
        form.addRow("MIDI OUT (computer → GT-1000)", self.output_combo)
        form.addRow("MIDI IN (GT-1000 → computer)", self.input_combo)
        row = QHBoxLayout()
        refresh = QPushButton("Refresh MIDI Ports")
        connect = QPushButton("Connect")
        disconnect = QPushButton("Disconnect")
        row.addWidget(refresh); row.addWidget(connect); row.addWidget(disconnect); row.addStretch()
        form.addRow(row)
        layout.addWidget(connection)

        test = QGroupBox("2. Run the read-only test")
        test_layout = QVBoxLayout(test)
        id_row = QHBoxLayout()
        self.device_id = QSpinBox()
        self.device_id.setRange(1, 32)
        self.device_id.setValue(17)
        self.device_id.setToolTip("Roland Device ID shown as 1–32; wire value is 00H–1FH. Default is usually 17.")
        self_test = QPushButton("Run Offline Protocol Self-Test")
        detect = QPushButton("Detect GT-1000 (Identity Request)")
        read = QPushButton("Read Current Temporary Patch Name")
        id_row.addWidget(QLabel("Roland Device ID"))
        id_row.addWidget(self.device_id)
        id_row.addWidget(self_test)
        id_row.addWidget(detect)
        id_row.addWidget(read)
        id_row.addStretch()
        test_layout.addLayout(id_row)
        self.result = QLabel("Not tested yet.")
        self.result.setWordWrap(True)
        self.result.setStyleSheet("font-size: 16px; padding: 8px;")
        test_layout.addWidget(self.result)
        layout.addWidget(test)

        log_group = QGroupBox("3. Save the test report")
        log_layout = QVBoxLayout(log_group)
        self.log_box = QPlainTextEdit()
        self.log_box.setReadOnly(True)
        log_layout.addWidget(self.log_box)
        log_row = QHBoxLayout()
        save = QPushButton("Save Test Report...")
        clear = QPushButton("Clear Log")
        log_row.addWidget(save); log_row.addWidget(clear); log_row.addStretch()
        log_layout.addLayout(log_row)
        layout.addWidget(log_group, 1)

        self.setCentralWidget(root)

        refresh.clicked.connect(self.refresh_ports)
        connect.clicked.connect(self.connect_ports)
        disconnect.clicked.connect(self.disconnect_ports)
        self_test.clicked.connect(self.run_offline_self_test)
        detect.clicked.connect(self.send_identity_request)
        read.clicked.connect(self.read_patch_name)
        save.clicked.connect(self.save_log)
        clear.clicked.connect(self.clear_log)

    def log(self, message):
        line = f"[{datetime.now().strftime('%H:%M:%S')}] {message}"
        self.log_lines.append(line)
        self.log_box.appendPlainText(line)

    @staticmethod
    def hex_bytes(raw):
        return " ".join(f"{b:02X}" for b in bytes(raw))

    def refresh_ports(self):
        old_out = self.output_combo.currentText()
        old_in = self.input_combo.currentText()
        try:
            outputs = mido.get_output_names()
            inputs = mido.get_input_names()
        except Exception as exc:
            outputs, inputs = [], []
            self.log(f"MIDI discovery error: {exc}")
        self.output_combo.clear(); self.output_combo.addItems(outputs)
        self.input_combo.clear(); self.input_combo.addItems(inputs)
        if old_out in outputs: self.output_combo.setCurrentText(old_out)
        if old_in in inputs: self.input_combo.setCurrentText(old_in)
        self.log(f"MIDI ports refreshed: {len(outputs)} output(s), {len(inputs)} input(s)")

    def connect_ports(self):
        self.disconnect_ports(log_it=False)
        out_name = self.output_combo.currentText().strip()
        in_name = self.input_combo.currentText().strip()
        if not out_name or not in_name:
            QMessageBox.warning(self, "GT-1000 Test Pilot", "Select both a MIDI OUT and MIDI IN port.")
            return
        try:
            self.outport = mido.open_output(out_name)
            self.inport = mido.open_input(in_name)
            self.log(f"Connected OUT={out_name!r} IN={in_name!r}")
            self.result.setText("Connected. Run Detect GT-1000, then read the current temporary patch name.")
        except Exception as exc:
            self.disconnect_ports(log_it=False)
            self.log(f"Connection failed: {exc}")
            QMessageBox.critical(self, "GT-1000 Test Pilot", str(exc))

    def disconnect_ports(self, log_it=True):
        for port in (self.inport, self.outport):
            if port is not None:
                try: port.close()
                except Exception: pass
        self.inport = self.outport = None
        self.pending_read = False
        if log_it:
            self.log("Disconnected")

    def send_raw_sysex(self, packet):
        if self.outport is None:
            raise RuntimeError("Connect the MIDI ports first.")
        self.log("TX: " + self.hex_bytes(packet))
        self.outport.send(mido.Message("sysex", data=packet[1:-1]))

    def run_offline_self_test(self):
        try:
            rq1 = build_rq1(0x10, PATCH_NAME_ADDRESS, PATCH_NAME_LENGTH)
            if rq1[:8] != bytes((0xF0, 0x41, 0x10, 0x00, 0x00, 0x00, 0x4F, 0x11)):
                raise ValueError("RQ1 header mismatch")
            name = b"SHEPHERD TEST  ".ljust(16, b" ")[:16]
            address = PATCH_NAME_ADDRESS
            checksum = roland_checksum((*address, *name))
            dt1 = bytes((0xF0, 0x41, 0x10, *MODEL_ID, 0x12, *address, *name, checksum, 0xF7))
            dev, parsed_address, data = parse_gt1000_dt1(dt1)
            decoded = decode_patch_name(data)
            if dev != 0x10 or parsed_address != PATCH_NAME_ADDRESS or decoded != "SHEPHERD TEST":
                raise ValueError("Offline round-trip mismatch")
            self.log("PASS — offline protocol self-test")
            self.result.setText("OFFLINE SELF-TEST PASS — RQ1 framing, DT1 parsing, checksum, address handling, and patch-name decoding are working.")
        except Exception as exc:
            self.log(f"FAIL — offline protocol self-test: {exc}")
            self.result.setText(f"OFFLINE SELF-TEST FAIL — {exc}")

    def send_identity_request(self):
        try:
            packet = bytes((0xF0, 0x7E, 0x7F, 0x06, 0x01, 0xF7))
            self.send_raw_sysex(packet)
            self.result.setText("Identity Request sent. Waiting for GT-1000 reply...")
        except Exception as exc:
            QMessageBox.critical(self, "GT-1000 Test Pilot", str(exc))

    def read_patch_name(self):
        try:
            wire_id = self.detected_device_id if self.detected_device_id is not None else self.device_id.value() - 1
            packet = build_rq1(wire_id, PATCH_NAME_ADDRESS, PATCH_NAME_LENGTH)
            self.send_raw_sysex(packet)
            self.pending_read = True
            self.result.setText("RQ1 sent. Waiting for the GT-1000 temporary patch name...")
        except Exception as exc:
            QMessageBox.critical(self, "GT-1000 Test Pilot", str(exc))

    def poll_midi(self):
        if self.inport is None:
            return
        try:
            messages = list(self.inport.iter_pending())
        except Exception as exc:
            self.log(f"MIDI receive error: {exc}")
            return
        for msg in messages:
            if msg.type != "sysex":
                continue
            raw = bytes((0xF0, *msg.data, 0xF7))
            self.log("RX: " + self.hex_bytes(raw))

            # Universal Identity Reply
            if len(raw) >= 15 and raw[1] == 0x7E and raw[3:5] == bytes((0x06, 0x02)):
                if raw[5] == 0x41 and tuple(raw[6:8]) == (0x4F, 0x03):
                    self.detected_device_id = raw[2]
                    shown = self.detected_device_id + 1 if self.detected_device_id <= 0x1F else self.detected_device_id
                    if 1 <= shown <= 32:
                        self.device_id.setValue(shown)
                    self.log(f"PASS — GT-1000/GT-1000CORE identity detected, wire device ID={self.detected_device_id:02X}")
                    self.result.setText(f"GT-1000 detected. Roland Device ID = {shown}. Now click Read Current Temporary Patch Name.")
                continue

            try:
                dev, address, data = parse_gt1000_dt1(raw)
            except Exception as exc:
                self.log(f"Ignored SysEx: {exc}")
                continue

            if address != PATCH_NAME_ADDRESS:
                self.log("Valid GT-1000 DT1 received at another address: " + self.hex_bytes(address))
                continue
            try:
                name = decode_patch_name(data)
            except Exception as exc:
                self.log(f"Patch-name decode failed: {exc}")
                continue
            self.pending_read = False
            self.log(f"PASS — temporary patch name = {name!r}")
            self.result.setText(
                f"HARDWARE READ PASS — GT-1000 reported temporary patch name: {name!r}\n\n"
                "Confirm that this matches the patch name shown on the GT-1000, then save the test report."
            )

    def save_log(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Save GT-1000 Test Report", "Shepherd_GT1000_Test_Report.txt", "Text Files (*.txt)"
        )
        if not path:
            return
        header = [
            f"Shepherd GT-1000 Test Pilot v{APP_VERSION}",
            "READ ONLY hardware validation report",
            f"Created: {datetime.now().isoformat(timespec='seconds')}",
            "",
        ]
        Path(path).write_text("\n".join(header + self.log_lines) + "\n", encoding="utf-8")
        self.log(f"Saved test report: {path}")

    def clear_log(self):
        self.log_lines.clear()
        self.log_box.clear()

    def closeEvent(self, event):
        self.disconnect_ports(log_it=False)
        super().closeEvent(event)


def main():
    app = QApplication(sys.argv)
    window = TestPilotWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
