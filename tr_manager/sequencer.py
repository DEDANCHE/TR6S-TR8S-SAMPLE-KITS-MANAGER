"""High-precision 24 PPQN MIDI Clock & TR Step Sequencer engine (Windows/macOS/Linux)."""

from __future__ import annotations

import ctypes
import platform
import random
import threading
import time
from typing import Callable, List, Optional, Sequence

from .format_t8p_t6p import PatternData
from .usb_midi import TR8S_VOICE_CCS

MIDI_CLOCK = 0xF8
MIDI_START = 0xFA
MIDI_CONTINUE = 0xFB
MIDI_STOP = 0xFC

_TRACK_NOTE_MAP = {v["track"]: int(v["note"]) for v in TR8S_VOICE_CCS}
_TRACK_CC_MAP = {v["track"]: v for v in TR8S_VOICE_CCS}


class TRClockSequencer:
    """24 PPQN MIDI Clock & Pattern Sequencer with Variation Chaining (Song Mode) & Slave Clock."""

    def __init__(
        self,
        send_realtime_cb: Optional[Callable[[int], None]] = None,
        send_note_on_cb: Optional[Callable[[int, int, int], None]] = None,
        on_step_cb: Optional[Callable[[int, int], None]] = None,
        send_cc_cb: Optional[Callable[[int, int, int], None]] = None,
    ) -> None:
        self._send_realtime = send_realtime_cb
        self._send_note_on = send_note_on_cb
        self._on_step = on_step_cb
        self._send_cc = send_cc_cb

        self.pattern: Optional[PatternData] = None
        self.bpm: float = 120.0
        self.channel: int = 9  # 0-indexed Ch 10
        self.send_midi_clock: bool = True
        self.send_midi_notes: bool = True
        self.chain: List[int] = [0]

        self._running = False
        self._slave_mode = False
        self._slave_running = False
        self._slave_tick = 0
        self._slave_step = 0
        self._slave_chain_pos = 0
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()

    @property
    def is_running(self) -> bool:
        return self._running or self._slave_mode

    def set_chain(self, var_indices: Sequence[int]) -> None:
        clean = [max(0, min(7, int(i))) for i in var_indices]
        with self._lock:
            self.chain = clean or [0]

    def start(self, pattern: PatternData, bpm: float, var_indices: Sequence[int] = (0,), channel: int = 9) -> None:
        self.stop()
        self.pattern = pattern
        self.bpm = max(40.0, min(240.0, float(bpm)))
        self.channel = channel & 0x0F
        self.set_chain(var_indices)
        self._running = True
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()

    def start_slave(self, pattern: PatternData, var_indices: Sequence[int] = (0,), channel: int = 9) -> None:
        self.stop()
        self.pattern = pattern
        self.channel = channel & 0x0F
        self.set_chain(var_indices)
        self._slave_mode = True
        self._slave_running = False
        self._slave_tick = 0
        self._slave_step = 0
        self._slave_chain_pos = 0

    def stop(self) -> None:
        self._running = False
        self._slave_mode = False
        self._slave_running = False
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=0.5)
        self._thread = None

    def _execute_step(self, var_idx: int, cur_step: int) -> None:
        if self.pattern is None:
            return
        var = self.pattern.variations[var_idx]
        if self.send_midi_notes:
            for pid, steps in var.tracks.items():
                if cur_step < len(steps):
                    st = steps[cur_step]
                    if self._send_cc:
                        cc_info = _TRACK_CC_MAP.get(pid)
                        if cc_info:
                            for attr, cc_key in (("motion_tune", "tune"), ("motion_decay", "decay"), ("motion_ctrl", "ctrl")):
                                val = getattr(st, attr, -1)
                                if 0 <= val <= 127:
                                    try:
                                        self._send_cc(self.channel, int(cc_info[cc_key]), int(val))
                                    except Exception:
                                        pass
                    if self._send_note_on and st.trigger and (st.probability >= 100 or random.randint(1, 100) <= st.probability):
                        note = _TRACK_NOTE_MAP.get(pid)
                        if note is not None:
                            vel = max(1, min(127, 122 if st.accent else st.velocity))
                            try:
                                self._send_note_on(self.channel, note, vel)
                            except Exception:
                                pass

        if self._on_step:
            try:
                self._on_step(var_idx, cur_step)
            except Exception:
                pass

    def process_realtime_byte(self, status: int) -> None:
        if not self._slave_mode or self.pattern is None:
            return
        if status == MIDI_START:
            self._slave_running = True
            self._slave_tick = 0
            self._slave_step = 0
            self._slave_chain_pos = 0
        elif status == MIDI_CONTINUE:
            self._slave_running = True
        elif status == MIDI_STOP:
            self._slave_running = False
        elif status == MIDI_CLOCK and self._slave_running:
            if self._slave_tick % 6 == 0:
                with self._lock:
                    cur_chain = list(self.chain)
                var_idx = cur_chain[self._slave_chain_pos % len(cur_chain)]
                var = self.pattern.variations[var_idx]
                cur_step = self._slave_step % max(1, var.length)
                self._execute_step(var_idx, cur_step)
                self._slave_step += 1
                if self._slave_step >= var.length:
                    self._slave_step = 0
                    self._slave_chain_pos = (self._slave_chain_pos + 1) % len(cur_chain)
            self._slave_tick += 1

    def _run_loop(self) -> None:
        is_windows = platform.system() == "Windows"
        if is_windows:
            try:
                ctypes.windll.winmm.timeBeginPeriod(1)
            except Exception:
                is_windows = False

        try:
            if self.send_midi_clock and self._send_realtime:
                try:
                    self._send_realtime(MIDI_START)
                except Exception:
                    pass

            tick_idx = 0
            chain_pos = 0
            step_idx = 0
            next_tick = time.perf_counter()

            while self._running:
                if self.send_midi_clock and self._send_realtime:
                    try:
                        self._send_realtime(MIDI_CLOCK)
                    except Exception:
                        pass

                if tick_idx % 6 == 0 and self.pattern is not None:
                    with self._lock:
                        cur_chain = list(self.chain)
                    var_idx = cur_chain[chain_pos % len(cur_chain)]
                    var = self.pattern.variations[var_idx]
                    cur_step = step_idx % max(1, var.length)
                    self._execute_step(var_idx, cur_step)

                    step_idx += 1
                    if step_idx >= var.length:
                        step_idx = 0
                        chain_pos = (chain_pos + 1) % len(cur_chain)

                tick_idx += 1
                tick_dur = 60.0 / (max(40.0, min(240.0, self.bpm)) * 24.0)
                next_tick += tick_dur
                now = time.perf_counter()
                if next_tick < now - 0.05:
                    next_tick = now
                sleep_s = next_tick - now
                if sleep_s > 0.002:
                    time.sleep(sleep_s - 0.001)
                while time.perf_counter() < next_tick and self._running:
                    pass
        finally:
            if self.send_midi_clock and self._send_realtime:
                try:
                    self._send_realtime(MIDI_STOP)
                except Exception:
                    pass
            if is_windows:
                try:
                    ctypes.windll.winmm.timeEndPeriod(1)
                except Exception:
                    pass
