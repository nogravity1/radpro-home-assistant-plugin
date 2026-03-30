"""Serial client for Rad Pro devices."""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass
from typing import Any

import serial
from serial import SerialException


NUMBER_RE = re.compile(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")


class RadProError(Exception):
    """Raised when the Rad Pro device returns an error or times out."""

    def __init__(self, message: str, *, retryable: bool = True) -> None:
        """Initialize the error.

        Args:
            message: Human-readable error message.
            retryable: Whether the operation should be retried.
        """
        super().__init__(message)
        self.retryable = retryable


@dataclass
class RadProResponse:
    """Parsed response from the device."""

    raw: str
    value: Any


class RadProSerial:
    """Talks to a Rad Pro over USB serial."""

    def __init__(
        self,
        port: str,
        baudrate: int,
        timeout: float,
        eol: str = "\r\n",
        retries: int = 2,
        reopen_delay: float = 0.25,
    ) -> None:
        """Initialize the serial client.

        Args:
            port: Serial device path.
            baudrate: Baud rate for the connection.
            timeout: Read/write timeout in seconds.
            eol: Line ending to append to commands.
            retries: Number of retry attempts for transient serial failures.
            reopen_delay: Delay before retrying after a transient failure.
        """
        self._port = port
        self._baudrate = baudrate
        self._timeout = timeout
        self._eol = eol
        self._retries = max(0, retries)
        self._reopen_delay = max(0.0, reopen_delay)
        self._lock = threading.Lock()

    @property
    def port(self) -> str:
        """Return the configured serial port path."""
        return self._port

    def close(self) -> None:
        """Compatibility no-op.

        The client now uses short-lived serial connections per query, so there is
        no persistent handle to close.
        """
        return

    def _open_serial(self) -> serial.Serial:
        """Open a fresh serial connection."""
        return serial.Serial(
            self._port,
            self._baudrate,
            timeout=self._timeout,
            write_timeout=self._timeout,
        )

    @staticmethod
    def _close_serial(ser: serial.Serial | None) -> None:
        """Best-effort close for a serial connection."""
        if ser is None:
            return
        try:
            if ser.is_open:
                ser.close()
        except SerialException:
            pass

    @staticmethod
    def _prepare_serial(ser: serial.Serial) -> None:
        """Prepare a serial connection before use."""
        try:
            ser.reset_input_buffer()
        except SerialException as err:
            raise RadProError(f"Failed to prepare serial port: {err}") from err

    @staticmethod
    def _write_command(ser: serial.Serial, payload: bytes, command: str) -> None:
        """Write a command to the device."""
        try:
            ser.write(payload)
            ser.flush()
        except SerialException as err:
            raise RadProError(f"Failed to write command {command}: {err}") from err

    def _read_response(
        self,
        ser: serial.Serial,
        max_lines: int,
    ) -> RadProResponse:
        """Read and parse the first usable response line."""
        response_lines: list[str] = []

        for _ in range(max_lines):
            try:
                raw = ser.readline()
            except SerialException as err:
                raise RadProError(f"Serial read error: {err}") from err

            if not raw:
                continue

            line = raw.decode(errors="ignore").strip()
            if not line:
                continue

            response_lines.append(line)
            upper = line.upper()

            if upper.startswith("ERR") or "ERROR" in upper:
                raise RadProError(f"Device error: {line}", retryable=False)

            if line.startswith("GET "):
                continue

            value = self._parse_value(line)
            return RadProResponse(raw=line, value=value)

        if response_lines:
            raise RadProError("No parsable response")
        raise RadProError("No response")

    def _query_once(self, command: str, max_lines: int = 6) -> RadProResponse:
        """Execute a single query with a fresh serial connection."""
        payload = f"{command}{self._eol}".encode("ascii", errors="ignore")
        ser: serial.Serial | None = None

        try:
            try:
                ser = self._open_serial()
            except SerialException as err:
                raise RadProError(
                    f"Failed to open serial port {self._port}: {err}"
                ) from err

            self._prepare_serial(ser)
            self._write_command(ser, payload, command)
            return self._read_response(ser, max_lines)
        finally:
            self._close_serial(ser)

    def query(self, command: str, max_lines: int = 6) -> RadProResponse:
        """Send a command and parse the first usable response line.

        Args:
            command: Command string without EOL.
            max_lines: Maximum number of response lines to scan.

        Returns:
            Parsed RadProResponse with raw line and value.

        Raises:
            RadProError: When communication fails or no response is parsed.
        """
        with self._lock:
            last_error: RadProError | None = None

            for attempt in range(self._retries + 1):
                try:
                    return self._query_once(command, max_lines=max_lines)
                except RadProError as err:
                    last_error = err
                    if not err.retryable or attempt >= self._retries:
                        raise
                    if self._reopen_delay > 0:
                        time.sleep(self._reopen_delay)

            raise last_error or RadProError("Unknown serial error")

    def query_value(self, command: str) -> RadProResponse:
        """Convenience wrapper for query().

        Args:
            command: Command string without EOL.

        Returns:
            Parsed RadProResponse.
        """
        return self.query(command)

    @staticmethod
    def _parse_value(line: str) -> Any:
        """Parse a numeric value from a response line when possible.

        Args:
            line: Raw line from the device.

        Returns:
            int, float, or the original string when no number is found.
        """
        match = NUMBER_RE.search(line)
        if not match:
            return line

        value = match.group(0)
        if "." in value or "e" in value.lower():
            try:
                return float(value)
            except ValueError:
                return value

        try:
            return int(value)
        except ValueError:
            return value
