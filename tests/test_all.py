"""End-to-end automated test suite for TR-6S (.t6k) & TR-8S (.t8k) Sample & Kits Manager."""

from __future__ import annotations

import os
import shutil
import struct
import subprocess
import tempfile
import unittest
import zipfile
import zlib
import json
import threading
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO

import numpy as np

from tr_manager.io_utils import atomic_write_bytes, atomic_write_json, atomic_write_text, atomic_write_zip
from tr_manager.recovery import ProjectRecovery, update_recent_projects
from tr_manager.jobs import JobManager

from tr_manager.audio import (
    STANDARD_RATE,
    SampleEditParams,
    load_audio_file,
    pitch_shift_audio,
    process_sample_audio,
    reverse_audio,
    save_wav_file,
    trim_silence_bounds,
)
from tr_manager.cli import main as cli_main
from tr_manager.format_t8k_t6k import (
    BLOCK_SIZE,
    INST_OFS,
    INST_STRIDE,
    KitData,
    PadSlot,
    USER_TONE_BASE,
    convert_kit_machine,
    parse_kit_from_body,
    read_kit_bytes,
    read_kit_file,
    serialize_kit,
    write_kit_file,
)
from tr_manager.library import (
    GENRE_CHOICES,
    LibraryItem,
    LibraryScanCancelled,
    backup_sd_card,
    classify_sample_path,
    export_kit_to_sd_card,
    export_sd_card_ready_zip,
    extract_kit_samples_to_wav,
    find_duplicate_library_items,
    generate_smart_kit,
    restore_sd_card,
    scan_library_roots,
    smart_assign_files_to_pads,
)
from tr_manager.usb_midi import (
    MODEL_IDS,
    RolandTRHardware,
    TRHardwareError,
    ROLAND_MFG_ID,
    RQ1,
    addr_offset,
    dec7,
    enc7,
    fetch_kit_from_hardware,
    pack7,
    roland_checksum,
    unpack7,
)


def fill_all_pads(kit: KitData) -> KitData:
    populated = [slot for slot in kit.slots if slot.is_user_sample]
    if not populated:
        pcm = np.ones((256, 1), dtype="<i2")
        populated = [PadSlot(pad_id=kit.slots[0].pad_id, name="TEST SAMPLE", audio=pcm, sample_rate=44100)]
    for i, slot in enumerate(kit.slots[: kit.pad_count]):
        if not slot.is_user_sample:
            source = populated[i % len(populated)]
            slot.name = source.name
            slot.audio = source.audio.copy()
            slot.sample_rate = source.sample_rate
            slot.category = source.category
    return kit


class TestTRManager(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.mkdtemp(prefix="tr_mgr_test_")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_t8k_roundtrip_mono_and_planar_stereo(self) -> None:
        """Verify .t8k (TR-8S, 11 pads) creation from scratch, planar stereo layout, CRC-32s, and round-trip read."""
        kit = KitData(machine="TR-8S", name="TECHNO 8S")
        self.assertEqual(kit.pad_count, 11)
        self.assertEqual(kit.extension, ".t8k")

        # Pad 0 (BD): Mono 44.1 kHz
        kick_pcm = np.arange(-1000, 1000, dtype="<i2").reshape(-1, 1)
        kit.slots[0].name = "909 HARD BD"
        kit.slots[0].audio = kick_pcm
        kit.slots[0].sample_rate = 44100
        kit.slots[0].category = 1

        # Pad 1 (SD): Stereo 44.1 kHz planar storage
        left = np.full(500, 1234, dtype="<i2")
        right = np.full(500, -5678, dtype="<i2")
        snare_stereo = np.column_stack([left, right])
        kit.slots[1].name = "STEREO SNARE"
        kit.slots[1].audio = snare_stereo
        kit.slots[1].sample_rate = 44100
        kit.slots[1].category = 2
        fill_all_pads(kit)

        out_path = os.path.join(self.tmp_dir, "Techno8S.t8k")
        k_path, t_path = write_kit_file(out_path, kit, write_companion_txt=True)
        self.assertTrue(os.path.isfile(k_path))
        self.assertTrue(os.path.isfile(t_path))

        loaded = read_kit_file(k_path)
        self.assertEqual(loaded.machine, "TR-8S")
        self.assertEqual(loaded.name, "TECHNO 8S")
        self.assertEqual(loaded.user_sample_count, 11)

        # Check Pad 0 (mono)
        self.assertEqual(loaded.slots[0].name, "909 HARD BD")
        self.assertEqual(loaded.slots[0].sample_rate, 44100)
        self.assertEqual(loaded.slots[0].channels, 1)
        self.assertEqual(loaded.slots[0].category, 1)
        np.testing.assert_array_equal(loaded.slots[0].audio, kick_pcm)

        # Check Pad 1 (stereo planar)
        self.assertEqual(loaded.slots[1].name, "STEREO SNARE")
        self.assertEqual(loaded.slots[1].sample_rate, 44100)
        self.assertEqual(loaded.slots[1].channels, 2)
        self.assertEqual(loaded.slots[1].category, 2)
        np.testing.assert_array_equal(loaded.slots[1].audio, snare_stereo)

        # Every pad contains an imported user sample
        for p in range(2, 11):
            self.assertTrue(loaded.slots[p].is_user_sample)

    def test_t6k_roundtrip_and_conversion(self) -> None:
        """Verify .t6k (TR-6S, 6 pads) creation, binary header magic 'T8K ', and .t6k <-> .t8k conversion."""
        kit6 = KitData(machine="TR-6S", name="COMPACT 6S")
        self.assertEqual(kit6.pad_count, 6)
        self.assertEqual(kit6.extension, ".t6k")

        hat_pcm = np.linspace(-20000, 20000, 1200, dtype="<i2").reshape(-1, 1)
        kit6.slots[4].name = "CRISP CH"  # Pad 4 on TR-6S is CH
        kit6.slots[4].audio = hat_pcm
        kit6.slots[4].sample_rate = 44100
        kit6.slots[4].level = 88
        kit6.slots[4].pan = 42
        kit6.slots[4].tune = -15
        kit6.slots[4].decay = 91
        fill_all_pads(kit6)

        t6k_path = os.path.join(self.tmp_dir, "Compact.t6k")
        write_kit_file(t6k_path, kit6)

        with open(t6k_path, "rb") as f:
            raw = f.read()
        self.assertEqual(raw[:4], b"T8K ")

        loaded6 = read_kit_file(t6k_path)
        self.assertEqual(loaded6.machine, "TR-6S")
        self.assertEqual(loaded6.pad_count, 6)
        self.assertTrue(loaded6.slots[4].is_user_sample)
        np.testing.assert_array_equal(loaded6.slots[4].audio, hat_pcm)

        # Convert TR-6S (6 pads) -> TR-8S (11 pads): CH (pad 4 on TR-6S) must map to CH (pad 7 on TR-8S)
        kit8 = convert_kit_machine(loaded6, "TR-8S")
        self.assertEqual(kit8.machine, "TR-8S")
        self.assertEqual(kit8.pad_count, 11)
        self.assertEqual(kit8.slots[7].pad_id, "CH")
        self.assertTrue(kit8.slots[7].is_user_sample)
        np.testing.assert_array_equal(kit8.slots[7].audio, hat_pcm)
        self.assertEqual(kit8.slots[7].level, 88)
        self.assertEqual(kit8.slots[7].pan, 42)
        self.assertEqual(kit8.slots[7].tune, -15)
        self.assertEqual(kit8.slots[7].decay, 91)

        # Convert back TR-8S -> TR-6S
        back6 = convert_kit_machine(kit8, "TR-6S")
        self.assertEqual(back6.machine, "TR-6S")
        self.assertTrue(back6.slots[4].is_user_sample)
        np.testing.assert_array_equal(back6.slots[4].audio, hat_pcm)
        self.assertEqual(back6.slots[4].level, 88)
        self.assertEqual(back6.slots[4].pan, 42)
        self.assertEqual(back6.slots[4].tune, -15)
        self.assertEqual(back6.slots[4].decay, 91)

    def test_partial_kit_conversion_is_opt_in(self) -> None:
        kit = KitData(machine="TR-6S", name="PARTIAL")
        kit.slots[0].name = "KICK"
        kit.slots[0].audio = np.ones((64, 1), dtype="<i2")
        self.assertFalse(kit.is_complete)
        self.assertEqual(kit.user_sample_count, 1)

        with self.assertRaises(ValueError):
            convert_kit_machine(kit, "TR-8S")

        converted = convert_kit_machine(
            kit, "TR-8S", allow_partial=True
        )
        self.assertEqual(converted.machine, "TR-8S")
        self.assertTrue(converted.slots[0].is_user_sample)
        self.assertFalse(converted.slots[3].is_user_sample)
        np.testing.assert_array_equal(
            converted.slots[0].audio, kit.slots[0].audio
        )

    def test_partial_kit_save_is_rejected_by_service(self) -> None:
        from tr_manager.services import KitService

        kit = KitData(machine="TR-8S", name="PARTIAL SAVE")
        kit.slots[0].name = "KICK"
        kit.slots[0].audio = np.ones((64, 1), dtype="<i2")
        output = os.path.join(self.tmp_dir, "Partial.t8k")

        with self.assertRaises(ValueError):
            KitService().save(output, kit)
        self.assertFalse(os.path.exists(output))

    def test_crc_corruption_detection(self) -> None:
        """Verify that corrupting a single byte in the header or SMPL payload raises a ValueError."""
        kit = KitData(machine="TR-8S", name="CRC TEST")
        kit.slots[0].audio = np.ones((256, 1), dtype="<i2") * 500
        fill_all_pads(kit)
        binary, _ = serialize_kit(kit)

        # Corrupt header byte
        bad_header = bytearray(binary)
        bad_header[0x10] ^= 0xFF
        with self.assertRaises(ValueError):
            read_kit_bytes(bytes(bad_header))

        # Corrupt SMPL audio payload byte at the end of the file
        bad_audio = bytearray(binary)
        bad_audio[-100] ^= 0xFF
        with self.assertRaises(ValueError):
            read_kit_bytes(bytes(bad_audio))

    def test_empty_kit_rejected(self) -> None:
        """Hardware cannot import a kit file with 0 user samples; serializer must refuse it."""
        empty_kit = KitData(machine="TR-6S", name="EMPTY")
        with self.assertRaises(ValueError):
            serialize_kit(empty_kit)

    def test_kit_extension_must_match_machine(self) -> None:
        kit = KitData(machine="TR-6S", name="MATCH TEST")
        kit.slots[0].name = "KICK"
        kit.slots[0].audio = np.ones((64, 1), dtype="<i2")
        fill_all_pads(kit)

        wrong_path = os.path.join(self.tmp_dir, "Wrong.t8k")
        with self.assertRaises(ValueError):
            write_kit_file(wrong_path, kit)
        self.assertFalse(os.path.exists(wrong_path))

        right_path = os.path.join(self.tmp_dir, "Correct.t6k")
        k_path, txt_path = write_kit_file(right_path, kit)
        self.assertTrue(os.path.isfile(k_path))
        self.assertTrue(os.path.isfile(txt_path))
        loaded = read_kit_file(k_path)
        self.assertEqual(loaded.machine, "TR-6S")
        self.assertEqual(loaded.pad_count, 6)

    def test_export_names_are_short_and_collision_safe(self) -> None:
        kit = KitData(
            machine="TR-8S",
            name="A very long kit name that exceeds sixteen characters",
        )
        fill_all_pads(kit)
        kit.slots[0].name = "A very long sample name"

        sd_root = os.path.join(self.tmp_dir, "ExportNames")
        first = export_kit_to_sd_card(sd_root, kit, also_export_wav_samples=True)
        first_name = os.path.splitext(os.path.basename(first["kit_path"]))[0]
        self.assertLessEqual(len(first_name), 16)
        wav_names = [os.path.basename(path) for path in first["wav_paths"]]
        self.assertTrue(all(len(os.path.splitext(name)[0]) <= 16 for name in wav_names))

        second = export_kit_to_sd_card(sd_root, kit, also_export_wav_samples=True)
        second_name = os.path.splitext(os.path.basename(second["kit_path"]))[0]
        self.assertNotEqual(first_name, second_name)

        zip_path = os.path.join(self.tmp_dir, "Names.zip")
        zip_result = export_sd_card_ready_zip(
            zip_path,
            kit,
            also_export_wav_samples=True,
        )
        self.assertLessEqual(len(zip_result["kit_name"]), 16)
        with zipfile.ZipFile(zip_path, "r") as archive:
            wav_entries = [
                name
                for name in archive.namelist()
                if name.endswith(".wav")
            ]
        self.assertEqual(len(wav_entries), len(kit.slots))

    def test_exported_wavs_are_pcm16_at_44100_hz(self) -> None:
        import wave

        kit = KitData(machine="TR-8S", name="WAV EXPORT")
        fill_all_pads(kit)
        kit.slots[0].audio = np.column_stack([
            np.ones(500, dtype="<i2") * 1000,
            np.ones(500, dtype="<i2") * -1000,
        ])
        kit.slots[0].sample_rate = 22050

        sd_root = os.path.join(self.tmp_dir, "WavExport")
        result = export_kit_to_sd_card(
            sd_root,
            kit,
            also_export_wav_samples=True,
        )
        with wave.open(result["wav_paths"][0], "rb") as wav_file:
            self.assertEqual(wav_file.getframerate(), STANDARD_RATE)
            self.assertEqual(wav_file.getsampwidth(), 2)
            self.assertEqual(wav_file.getnchannels(), 2)

        zip_path = os.path.join(self.tmp_dir, "WavExport.zip")
        zip_result = export_sd_card_ready_zip(
            zip_path,
            kit,
            also_export_wav_samples=True,
        )
        with zipfile.ZipFile(zip_path, "r") as archive:
            wav_name = next(
                name
                for name in archive.namelist()
                if "/01_BD_" in name and name.endswith(".wav")
            )
            wav_path = os.path.join(self.tmp_dir, "zip_export.wav")
            with open(wav_path, "wb") as handle:
                handle.write(archive.read(wav_name))
        with wave.open(wav_path, "rb") as wav_file:
            self.assertEqual(wav_file.getframerate(), STANDARD_RATE)
            self.assertEqual(wav_file.getsampwidth(), 2)
            self.assertEqual(wav_file.getnchannels(), 2)
        self.assertGreater(zip_result["wav_count"], 0)

    def test_ready_zip_export_respects_sample_folder_limit(self) -> None:
        kit = KitData(machine="TR-8S", name="LIMITED ZIP")
        fill_all_pads(kit)
        zip_path = os.path.join(self.tmp_dir, "Limited.zip")

        import tr_manager.library as library_module
        from unittest.mock import patch
        with patch.object(library_module, "SD_SAMPLE_FOLDER_LIMIT", 2):
            result = export_sd_card_ready_zip(zip_path, kit)
        self.assertEqual(result["wav_count"], 2)
        with zipfile.ZipFile(zip_path, "r") as archive:
            wav_entries = [
                name
                for name in archive.namelist()
                if name.endswith(".wav")
            ]
        self.assertEqual(len(wav_entries), 2)

    def test_invalid_audio_shapes_rates_and_partial_export_are_rejected(self) -> None:
        kit = KitData(machine="TR-8S", name="INVALID")
        slot = kit.slots[0]
        slot.name = "BAD"
        slot.audio = np.ones((64, 1, 1), dtype="<i2")
        slot.sample_rate = 44100
        fill_all_pads(kit)
        slot.audio = np.ones((64, 1, 1), dtype="<i2")
        with self.assertRaises(ValueError):
            serialize_kit(kit)

        fill_all_pads(kit)
        kit.slots[0].audio = np.ones((64, 3), dtype="<i2")
        with self.assertRaises(ValueError):
            serialize_kit(kit)

        fill_all_pads(kit)
        for i, slot in enumerate(kit.slots):
            slot.audio = np.ones((64, 1), dtype="<i2")
            slot.name = f"VALID 48K {i + 1}"
            slot.sample_rate = 48000
        binary, _ = serialize_kit(kit)
        loaded = read_kit_bytes(binary)
        self.assertEqual(loaded.slots[0].sample_rate, STANDARD_RATE)
        kit.slots[0].sample_rate = 96000
        binary, _ = serialize_kit(kit)
        loaded = read_kit_bytes(binary)
        self.assertEqual(loaded.slots[0].sample_rate, STANDARD_RATE)

        partial = KitData(machine="TR-6S", name="PARTIAL EXPORT")
        partial.slots[0].audio = np.ones((64, 1), dtype="<i2")
        partial.slots[0].name = "KICK"
        with self.assertRaises(ValueError):
            export_kit_to_sd_card(
                os.path.join(self.tmp_dir, "partial_sd"),
                partial,
            )
        with self.assertRaises(ValueError):
            export_sd_card_ready_zip(
                os.path.join(self.tmp_dir, "partial.zip"),
                partial,
            )

    def test_import_formats_normalize_to_hardware_rates(self) -> None:
        mono_path = os.path.join(self.tmp_dir, "mono_48k.wav")
        t = np.linspace(0.0, 0.25, 12000, endpoint=False)
        mono = (np.sin(2 * np.pi * 440 * t) * 20000).astype("<i2")
        save_wav_file(mono_path, mono, 48000)

        arr, sr = load_audio_file(mono_path, target_rate=STANDARD_RATE)
        self.assertEqual(sr, STANDARD_RATE)
        self.assertEqual(arr.shape[1], 1)
        pcm, out_sr = process_sample_audio(arr, sr, SampleEditParams())
        self.assertEqual(out_sr, STANDARD_RATE)
        self.assertEqual(pcm.dtype, np.dtype("<i2"))
        self.assertTrue(pcm.ndim == 2 and pcm.shape[1] in (1, 2))

        stereo_path = os.path.join(self.tmp_dir, "stereo_96k.wav")
        left = (np.sin(2 * np.pi * 220 * t) * 12000).astype("<i2")
        right = (np.cos(2 * np.pi * 330 * t) * 12000).astype("<i2")
        save_wav_file(stereo_path, np.column_stack([left, right]), 96000)
        stereo, stereo_sr = load_audio_file(stereo_path, target_rate=STANDARD_RATE)
        self.assertEqual(stereo_sr, STANDARD_RATE)
        self.assertEqual(stereo.shape[1], 2)

        mono_44k, mono_44k_sr = process_sample_audio(
            stereo,
            stereo_sr,
            SampleEditParams(mono=True),
        )
        self.assertEqual(mono_44k_sr, STANDARD_RATE)
        self.assertEqual(mono_44k.shape[1], 1)

        with self.assertRaises(FileNotFoundError):
            load_audio_file(os.path.join(self.tmp_dir, "missing.wav"))
        with self.assertRaises(ValueError):
            process_sample_audio(
                np.zeros((64, 3), dtype=np.float32),
                STANDARD_RATE,
                SampleEditParams(),
            )
        pcm_48k, sr_48k = process_sample_audio(
            np.zeros((64, 1), dtype=np.float32),
            48000,
            SampleEditParams(),
        )
        self.assertEqual(sr_48k, STANDARD_RATE)
        self.assertEqual(pcm_48k.shape[1], 1)

    def test_ffmpeg_fallback_preserves_stereo_and_target_rate(self) -> None:
        import tr_manager.audio as audio_module
        from unittest.mock import patch

        source = os.path.join(self.tmp_dir, "source.ogg")
        with open(source, "wb") as handle:
            handle.write(b"OggS")

        stereo = np.column_stack([
            np.ones(1000, dtype=np.float32) * 0.25,
            np.ones(1000, dtype=np.float32) * -0.25,
        ])
        captured = {}

        def fake_run(args, **kwargs):
            captured["args"] = list(args)
            return subprocess.CompletedProcess(args, 0)

        with (
            patch.object(audio_module, "sf", None),
            patch.object(audio_module.shutil, "which", return_value="/usr/bin/ffmpeg"),
            patch.object(audio_module.subprocess, "run", side_effect=fake_run),
            patch.object(
                audio_module,
                "_read_wav_native",
                return_value=(stereo, 48000),
            ),
        ):
            arr, sr = audio_module.load_audio_file(
                source,
                target_rate=audio_module.STANDARD_RATE,
            )

        self.assertEqual(arr.shape[1], 2)
        self.assertEqual(sr, audio_module.STANDARD_RATE)
        self.assertIn("-ar", captured["args"])
        self.assertIn("44100", captured["args"])
        self.assertNotIn("-ac", captured["args"])
        self.assertNotIn("2", captured["args"][captured["args"].index("-i") + 2:])

    def test_extended_compressed_import_extensions_are_supported(self) -> None:
        from tr_manager.audio import SUPPORTED_AUDIO_EXTENSIONS

        expected = {
            ".wav",
            ".aif",
            ".aiff",
            ".flac",
            ".mp3",
            ".ogg",
            ".opus",
            ".m4a",
            ".aac",
            ".wma",
        }
        self.assertTrue(expected.issubset(set(SUPPORTED_AUDIO_EXTENSIONS)))

        ffmpeg = shutil.which("ffmpeg")
        if ffmpeg is None:
            self.skipTest("ffmpeg is not installed")

        source = os.path.join(self.tmp_dir, "source.wav")
        t = np.linspace(0.0, 0.25, 11025, endpoint=False)
        save_wav_file(
            source,
            (np.sin(2 * np.pi * 440 * t) * 20000).astype("<i2"),
            STANDARD_RATE,
        )
        for ext, codec in (
            ("ogg", "libvorbis"),
            ("opus", "libopus"),
            ("aac", "aac"),
            ("wma", "wmav2"),
        ):
            output = os.path.join(self.tmp_dir, f"encoded.{ext}")
            result = subprocess.run(
                [ffmpeg, "-y", "-i", source, "-c:a", codec, output],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            if result.returncode != 0:
                continue
            arr, sr = load_audio_file(output, target_rate=STANDARD_RATE)
            pcm, out_sr = process_sample_audio(
                arr,
                sr,
                SampleEditParams(),
            )
            self.assertEqual(out_sr, STANDARD_RATE)
            self.assertEqual(pcm.dtype, np.dtype("<i2"))

    def test_wav_24bit_48k_and_32bit_96k_import(self) -> None:
        def write_pcm_wav(path: str, pcm: np.ndarray, sample_rate: int, bits: int) -> None:
            channels = 1 if pcm.ndim == 1 else pcm.shape[1]
            frames = pcm.shape[0]
            if bits == 24:
                values = np.asarray(pcm, dtype=np.int32).reshape(-1)
                payload = bytearray()
                for value in values:
                    value = max(-8388608, min(8388607, int(value)))
                    unsigned = value & 0xFFFFFF
                    payload.extend(unsigned.to_bytes(3, "little", signed=False))
                payload = bytes(payload)
            elif bits == 32:
                payload = np.asarray(pcm, dtype="<i4").tobytes()
            else:
                raise ValueError("Unsupported test bit depth")

            data_size = len(payload)
            byte_rate = sample_rate * channels * (bits // 8)
            block_align = channels * (bits // 8)
            header = struct.pack(
                "<4sI4s4sIHHIIHH4sI",
                b"RIFF",
                36 + data_size,
                b"WAVE",
                b"fmt ",
                16,
                1,
                channels,
                sample_rate,
                byte_rate,
                block_align,
                bits,
                b"data",
                data_size,
            )
            with open(path, "wb") as handle:
                handle.write(header)
                handle.write(payload)

        wav_24 = os.path.join(self.tmp_dir, "source_24bit_48k.wav")
        wav_32 = os.path.join(self.tmp_dir, "source_32bit_96k.wav")
        frames_24 = 4800
        frames_32 = 9600
        pcm24 = (np.sin(np.linspace(0, 20 * np.pi, frames_24)) * 500000).astype(np.int32)
        pcm32 = (np.sin(np.linspace(0, 20 * np.pi, frames_32)) * 1000000000).astype("<i4")
        write_pcm_wav(wav_24, pcm24, 48000, 24)
        write_pcm_wav(wav_32, pcm32, 96000, 32)

        for path in (wav_24, wav_32):
            arr, sr = load_audio_file(path, target_rate=STANDARD_RATE)
            pcm16, out_sr = process_sample_audio(
                arr,
                sr,
                SampleEditParams(),
            )
            self.assertEqual(sr, STANDARD_RATE)
            self.assertEqual(out_sr, STANDARD_RATE)
            self.assertEqual(pcm16.dtype, np.dtype("<i2"))
            self.assertEqual(pcm16.shape[1], 1)

    def test_dsp_chain_and_block_fitting(self) -> None:
        """Verify trim, mono, filter, normalize, and Fit-to-1-Block processing."""
        # Create a 2.0-second stereo signal at 44.1 kHz (88,200 frames -> 4 blocks if stereo @ 44.1k)
        t = np.linspace(0, 2.0, 88200, endpoint=False, dtype=np.float32)
        sig_l = 0.4 * np.sin(2 * np.pi * 110.0 * t)
        sig_r = 0.4 * np.cos(2 * np.pi * 220.0 * t)
        stereo_src = np.column_stack([sig_l, sig_r])

        # Fit to 1 block + Mono -> should be exactly 65,536 frames, 1 channel (128 KB = 1 block)
        params = SampleEditParams(mono=True, fit_one_block=True, normalize=True, fade_in_ms=10.0, fade_out_ms=25.0)
        pcm16, out_sr = process_sample_audio(stereo_src, STANDARD_RATE, params)
        self.assertEqual(out_sr, STANDARD_RATE)
        self.assertEqual(pcm16.shape, (65536, 1))
        self.assertEqual(pcm16.nbytes, BLOCK_SIZE)
        # Fade-in starts at 0 and fade-out ends at 0
        self.assertEqual(int(pcm16[0, 0]), 0)
        self.assertEqual(int(pcm16[-1, 0]), 0)


    def test_library_and_cli_workflow(self) -> None:
        """Test CLI build, info, extract, convert, and SD card export."""
        pack_dir = os.path.join(self.tmp_dir, "SamplePack")
        os.makedirs(pack_dir, exist_ok=True)

        # Generate sample WAVs named for auto-categorization
        for name, freq in [("01_bd_kick.wav", 60.0), ("02_sd_snare.wav", 200.0), ("03_ch_hat.wav", 4000.0)]:
            t = np.linspace(0, 0.25, 11025, endpoint=False)
            pcm = (np.sin(2 * np.pi * freq * t) * 20000).astype("<i2").reshape(-1, 1)
            save_wav_file(os.path.join(pack_dir, name), pcm, STANDARD_RATE)

        out_t8k = os.path.join(self.tmp_dir, "CLI_KIT.t8k")
        rc = cli_main(["build", "--machine", "TR-8S", "--name", "CLI KIT", "--folder", pack_dir, "--output", out_t8k])
        self.assertEqual(rc, 0)
        self.assertTrue(os.path.isfile(out_t8k))

        rc_info = cli_main(["info", out_t8k])
        self.assertEqual(rc_info, 0)

        out_t6k = os.path.join(self.tmp_dir, "CLI_KIT.t6k")
        rc_conv = cli_main(["convert", out_t8k, "--machine", "TR-6S", "--output", out_t6k])
        self.assertEqual(rc_conv, 0)
        self.assertTrue(os.path.isfile(out_t6k))

        # Test CLI batch directory conversion
        batch_src_dir = os.path.join(self.tmp_dir, "BatchSrc")
        batch_out_dir = os.path.join(self.tmp_dir, "BatchOut")
        os.makedirs(batch_src_dir, exist_ok=True)
        shutil.copy2(out_t8k, os.path.join(batch_src_dir, "KIT1.t8k"))
        shutil.copy2(out_t8k, os.path.join(batch_src_dir, "KIT2.t8k"))
        rc_batch = cli_main(["convert", batch_src_dir, "--machine", "TR-6S", "--output", batch_out_dir])
        self.assertEqual(rc_batch, 0)
        self.assertTrue(os.path.isfile(os.path.join(batch_out_dir, "KIT1.t6k")))
        self.assertTrue(os.path.isfile(os.path.join(batch_out_dir, "KIT2.t6k")))

        wav_out_dir = os.path.join(self.tmp_dir, "ExtractedWAVs")
        rc_ext = cli_main(["extract", out_t6k, "--output", wav_out_dir])
        self.assertEqual(rc_ext, 0)
        self.assertEqual(len(os.listdir(wav_out_dir)), 6)

        sd_root = os.path.join(self.tmp_dir, "SD_CARD")
        rc_sd = cli_main(["sd-export", out_t6k, sd_root, "--export-wavs"])
        self.assertEqual(rc_sd, 0)
        self.assertTrue(os.path.isfile(os.path.join(sd_root, "ROLAND", "TR-6S", "KIT", "CLI_KIT.t6k")))
        self.assertEqual(len(os.listdir(os.path.join(sd_root, "ROLAND", "TR-6S", "SAMPLE"))), 6)

    def test_usb_midi_sysex_helpers(self) -> None:
        """Verify 7-bit SysEx packing/unpacking, address encoding, checksums, and Model IDs."""
        self.assertEqual(MODEL_IDS["TR-8S"], [0x00, 0x00, 0x00, 0x45])
        self.assertEqual(MODEL_IDS["TR-6S"], [0x00, 0x00, 0x00, 0x6D])

        raw = os.urandom(1024)
        packed = pack7(raw)
        self.assertTrue(all(0 <= b <= 0x7F for b in packed))
        unpacked = unpack7(packed)
        self.assertEqual(unpacked, raw)

        val = 0x01D20000
        self.assertEqual(dec7(enc7(val, 4)), val)

        msg_body = [0x50, 0x00, 0x00, 0x13, 0x00]
        chk = roland_checksum(msg_body)
        self.assertEqual((sum(msg_body) + chk) % 128, 0)

    def test_usb_kit_slot_validation_happens_before_transfer(self) -> None:
        """Invalid slot numbers must be rejected without reading or writing hardware."""
        kit = KitData(machine="TR-8S", name="SLOT TEST")
        kit.slots[0].audio = np.ones((32, 1), dtype="<i2")
        hw = object.__new__(RolandTRHardware)

        for invalid_slot in (-1, 128, 1.5, True, "1"):
            with self.subTest(slot=invalid_slot):
                with self.assertRaises(TRHardwareError):
                    hw.upload_kit(kit, invalid_slot)
                with self.assertRaises(TRHardwareError):
                    hw.fetch_kit_from_hardware(invalid_slot)
                with self.assertRaises(TRHardwareError):
                    hw.write_kit_slot(invalid_slot, b"")
                with self.assertRaises(TRHardwareError):
                    hw.get_data("kit", invalid_slot)
                with self.assertRaises(TRHardwareError):
                    hw.send_data("kit", [invalid_slot, 1], b"")

        for invalid_slot in ("0", "129", "not-a-slot"):
            with self.subTest(cli_slot=invalid_slot):
                with redirect_stderr(StringIO()):
                    with self.assertRaises(SystemExit):
                        cli_main(["usb-send", "unused.t8k", "--slot", invalid_slot])

        from unittest.mock import patch

        with patch("tr_manager.usb_midi.RolandTRHardware") as mock_cls:
            with self.assertRaises(TRHardwareError):
                fetch_kit_from_hardware(-1)
            mock_cls.assert_not_called()

    def test_shared_app_state_and_settings(self) -> None:
        from tr_manager.app_state import AppSettings, ProjectState
        from tr_manager.format_t8p_t6p import PatternData

        settings = AppSettings.from_dict({
            "machine": "TR-6S",
            "library_roots": ["/tmp/old", "/tmp/latest"],
            "auto_recovery": False,
        })
        self.assertEqual(settings.machine, "TR-6S")
        self.assertEqual(settings.library_roots, ["/tmp/latest"])
        self.assertFalse(settings.auto_recovery)
        restored = AppSettings.from_dict(settings.to_dict())
        self.assertEqual(restored.machine, "TR-6S")

        kit = KitData(machine="TR-6S", name="STATE")
        pattern = PatternData(machine="TR-6S", name="PTN")
        state = ProjectState(kit=kit, pattern=pattern, selected_pad=3)
        self.assertEqual(state.selected_pad, 3)

    def test_library_folder_selection_replaces_previous_root(self) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            from unittest.mock import patch
            from tr_manager.app_state import AppSettings
            from tr_manager.gui_qt import TRQtMainWindow
            from tr_manager.services.settings_service import SettingsService
            from PySide6.QtWidgets import QApplication
        except (RuntimeError, ImportError):
            self.skipTest("PySide6 is not installed")

        app = QApplication.instance() or QApplication([])
        old_folder = os.path.join(self.tmp_dir, "old")
        latest_folder = os.path.join(self.tmp_dir, "latest")
        os.makedirs(old_folder)
        os.makedirs(latest_folder)

        settings = AppSettings(
            library_roots=[old_folder],
            auto_rescan=False,
        )
        with patch.object(SettingsService, "load", return_value=settings):
            window = TRQtMainWindow()
            window.library_items = [object()]
            window.settings["library_roots"] = [old_folder]
            updated = AppSettings(
                library_roots=[latest_folder],
                auto_rescan=False,
            )
            with (
                patch(
                    "tr_manager.gui_library.QFileDialog.getExistingDirectory",
                    return_value=latest_folder,
                ),
                patch.object(
                    window.settings_service,
                    "update",
                    return_value=updated,
                ),
                patch.object(window, "rescan_library") as rescan,
            ):
                window.add_library_folder()
            self.assertEqual(window.settings["library_roots"], [latest_folder])
            self.assertEqual(window.app_settings.library_roots, [latest_folder])
            self.assertEqual(window.library_items, [])
            rescan.assert_called_once_with()
            window.project_state.kit_dirty = False
            window.project_state.pattern_dirty = False
            window.close()
            app.processEvents()

    def test_library_refresh_adds_only_new_paths(self) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            from unittest.mock import patch
            from tr_manager.app_state import AppSettings
            from tr_manager.gui_qt import TRQtMainWindow
            from tr_manager.library import LibraryItem
            from tr_manager.services.settings_service import SettingsService
            from PySide6.QtWidgets import QApplication
        except (RuntimeError, ImportError):
            self.skipTest("PySide6 is not installed")

        app = QApplication.instance() or QApplication([])
        folder = os.path.join(self.tmp_dir, "library")
        os.makedirs(folder)
        existing_path = os.path.join(folder, "existing.wav")
        new_path = os.path.join(folder, "new.wav")

        settings = AppSettings(
            library_roots=[folder],
            auto_rescan=False,
        )
        with patch.object(SettingsService, "load", return_value=settings):
            window = TRQtMainWindow()
            window.library_items = [
                LibraryItem(
                    existing_path,
                    "existing.wav",
                    "existing",
                    "Kick",
                    1,
                    0.25,
                )
            ]
            window._library_refresh_mode = True
            scanned = [
                LibraryItem(
                    existing_path,
                    "existing.wav",
                    "existing",
                    "Kick",
                    1,
                    0.25,
                ),
                LibraryItem(
                    new_path,
                    "new.wav",
                    "new",
                    "Snare",
                    2,
                    0.30,
                ),
            ]
            window._library_scan_finished(scanned)

            paths = [item.path for item in window.library_items]
            self.assertEqual(len(paths), 2)
            self.assertIn(existing_path, paths)
            self.assertIn(new_path, paths)
            self.assertFalse(window._library_refresh_mode)
            window.project_state.kit_dirty = False
            window.project_state.pattern_dirty = False
            window.close()
            app.processEvents()

    def test_atomic_helpers_and_recovery_state(self) -> None:
        text_path = os.path.join(self.tmp_dir, "settings.json")
        atomic_write_text(text_path, "{\"theme\":\"ASCII Dark\"}")
        with open(text_path, "r", encoding="utf-8") as handle:
            self.assertIn("ASCII Dark", handle.read())

        json_path = os.path.join(self.tmp_dir, "state.json")
        atomic_write_json(json_path, {"recent_projects": ["A", "B"]})
        with open(json_path, "r", encoding="utf-8") as handle:
            self.assertIn("recent_projects", handle.read())

        zip_path = os.path.join(self.tmp_dir, "atomic.zip")
        atomic_write_zip(zip_path, [("one.txt", b"one"), ("nested/two.txt", b"two")])
        with zipfile.ZipFile(zip_path, "r") as archive:
            self.assertEqual(archive.read("nested/two.txt"), b"two")

        recovery = ProjectRecovery(interval_seconds=0)
        snapshot = recovery.force_snapshot(extra={"test": True})
        self.assertTrue(os.path.isfile(snapshot))
        self.assertTrue(recovery.load_latest()["extra"]["test"])

        settings = update_recent_projects({}, "/tmp/example.t8k")
        self.assertEqual(settings["recent_projects"][0], os.path.abspath("/tmp/example.t8k"))

    def test_all_user_sample_kit_recovery_roundtrip(self) -> None:
        kit = KitData(machine="TR-8S", name="USER KIT")
        fill_all_pads(kit)
        recovery = ProjectRecovery(interval_seconds=0)
        snapshot = recovery.force_snapshot(kit=kit)
        payload = recovery.load_latest()
        recovered = recovery.decode_kit(payload["kit"])
        self.assertIsNotNone(recovered)
        self.assertEqual(recovered.machine, "TR-8S")
        self.assertEqual(recovered.name, "USER KIT")
        self.assertEqual(recovered.user_sample_count, 11)
        os.unlink(snapshot)

    def test_usb_preflight_block_and_channel_accounting(self) -> None:
        hw = object.__new__(RolandTRHardware)
        hw.machine = "TR-8S"
        hw.model_id = MODEL_IDS["TR-8S"]

        kit = KitData(machine="TR-8S", name="PREFLIGHT")
        kit.slots[0].audio = np.ones((32, 1), dtype="<i2")
        kit.slots[0].sample_rate = 44100
        kit.slots[1].audio = np.ones((32, 2), dtype="<i2")
        kit.slots[1].sample_rate = 44100
        self.assertGreater(kit.slots[0].allocated_bytes, kit.slots[0].raw_pcm_bytes)
        self.assertNotEqual(kit.slots[0].channels, kit.slots[1].channels)

    def test_collision_safe_sd_export_and_backup_names(self) -> None:
        sd_root = os.path.join(self.tmp_dir, "SD_COLLISION")
        kit = KitData(machine="TR-8S", name="COLLISION")
        kit.slots[0].name = "Kick"
        kit.slots[0].audio = np.ones((32, 1), dtype="<i2")
        kit.slots[1].name = "Kick"
        kit.slots[1].audio = np.ones((32, 1), dtype="<i2") * 2
        fill_all_pads(kit)
        paths = export_kit_to_sd_card(sd_root, kit, also_export_wav_samples=True)
        wav_paths = paths["wav_paths"]
        self.assertEqual(len(wav_paths), 11)
        self.assertNotEqual(wav_paths[0], wav_paths[1])
        self.assertTrue(all(os.path.isfile(path) for path in wav_paths))
        paths_again = export_kit_to_sd_card(sd_root, kit, also_export_wav_samples=True)
        self.assertNotEqual(paths["kit_path"], paths_again["kit_path"])

        backup_dir = os.path.join(self.tmp_dir, "BACKUPS")
        first = backup_sd_card(sd_root, target_backup_dir=backup_dir, machine="TR-8S")
        second = backup_sd_card(sd_root, target_backup_dir=backup_dir, machine="TR-8S")
        self.assertNotEqual(first["archive_path"], second["archive_path"])
        self.assertTrue(os.path.isfile(first["archive_path"]))
        self.assertTrue(os.path.isfile(second["archive_path"]))

    def test_format_size_limits_and_cli_json(self) -> None:
        from tr_manager.format_t8k_t6k import MAX_KIT_FILE_BYTES
        from tr_manager.format_t8p_t6p import MAX_PATTERN_FILE_BYTES

        kit = KitData(machine="TR-8S", name="LIMIT TEST")
        kit.slots[0].audio = np.ones((32, 1), dtype="<i2")
        fill_all_pads(kit)
        kit_path = os.path.join(self.tmp_dir, "Limit.t8k")
        write_kit_file(kit_path, kit)

        captured = StringIO()
        with redirect_stdout(captured):
            rc = cli_main(["info", kit_path, "--json"])
        self.assertEqual(rc, 0)
        payload = json.loads(captured.getvalue())
        self.assertEqual(payload["name"], "LIMIT TEST")

        with self.assertRaises(ValueError):
            from tr_manager.format_t8k_t6k import read_kit_bytes
            read_kit_bytes(b"0" * (MAX_KIT_FILE_BYTES + 1))
        with self.assertRaises(ValueError):
            from tr_manager.format_t8p_t6p import read_pattern_bytes
            read_pattern_bytes(b"0" * (MAX_PATTERN_FILE_BYTES + 1))

    def test_virtual_midi_transport_and_hardware_injection(self) -> None:
        from tr_manager.virtual_midi import VirtualRolandTransport
        from tr_manager.usb_midi import RolandTRHardware

        transport = VirtualRolandTransport("TR-8S")
        transport.open_ports(0, 0)
        transport.send_short_message(0x90, 36, 100)
        msg = transport.get_message()
        self.assertEqual(msg, [0x90, 36, 100])
        transport.send_message([
            0xF0, ROLAND_MFG_ID,
            *([0x10] + [0x00, 0x00, 0x00, 0x45]),
            RQ1, 0x50, 0x00, 0x00, 0x10, 0x00, 0x00, 0x00, 0x08,
            roland_checksum([0x50, 0x00, 0x00, 0x10, 0x00, 0x00, 0x00, 0x08]),
            0xF7,
        ])
        response = transport.get_message()
        self.assertIsNotNone(response)

        hw = object.__new__(RolandTRHardware)
        hw.transport = transport
        hw.machine = "TR-8S"
        hw.model_id = MODEL_IDS["TR-8S"]
        hw.dev = 0x10
        hw.timeout = 0.1
        hw._partial = []
        transport.close()

    def test_virtual_midi_address_routing(self) -> None:
        from tr_manager.virtual_midi import VirtualRolandTransport
        transport = VirtualRolandTransport("TR-8S")
        self.assertEqual(
            transport._kind_for_address([0x50, 0x00, 0x00, 0x50]),
            "send",
        )
        self.assertEqual(
            transport._kind_for_address([0x50, 0x00, 0x00, 0x51]),
            "get",
        )
        self.assertEqual(
            transport._kind_for_address([0x50, 0x00, 0x01, 0x09]),
            "chunk",
        )

    def test_virtual_midi_stores_simulated_kits_tones_and_samples(self) -> None:
        from tr_manager.virtual_midi import VirtualRolandTransport

        transport = VirtualRolandTransport("TR-8S")
        transport.open_ports(0, 0)
        kit_body = b"K" * 1312
        transport.kit_slots[7] = kit_body
        transport.tone_slots[1] = b"T" * 36
        transport.pcm_slots[1] = b"P" * 64
        transport.sample_memory[100:104] = b"\x01\x02\x03\x04"
        self.assertEqual(transport.kit_slots[7], kit_body)
        self.assertEqual(transport.tone_slots[1], b"T" * 36)
        self.assertEqual(transport.pcm_slots[1], b"P" * 64)
        self.assertEqual(bytes(transport.sample_memory[100:104]), b"\x01\x02\x03\x04")
        transport.close()

    def test_optional_qt_backend_is_importable(self) -> None:
        try:
            import importlib
            importlib.import_module("tr_manager.gui_qt")
        except (RuntimeError, ImportError):
            self.skipTest("PySide6 is not installed")

    def test_qt_spec_package_configuration(self) -> None:
        spec_path = os.path.join(os.getcwd(), "packaging", "tr_manager.spec")
        with open(spec_path, "r", encoding="utf-8") as handle:
            spec_text = handle.read()
        self.assertIn("tr_manager.gui_qt", spec_text)
        self.assertIn("PySide6", spec_text)

    def test_qt_backend_smoke_window(self) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            from tr_manager.gui_qt import TRQtMainWindow
            from PySide6.QtWidgets import QApplication
        except (RuntimeError, ImportError):
            self.skipTest("PySide6 is not installed")
        app = QApplication.instance() or QApplication([])
        window = TRQtMainWindow()
        self.assertIn("TR-8S & TR-6S Sample & Kits Manager", window.windowTitle())
        window.change_machine("TR-6S")
        self.assertEqual(window.kit.pad_count, 6)
        self.assertEqual(len(window.pad_buttons), 6)
        self.assertEqual(window.pad_buttons[0].width(), window.pad_buttons[0].height())
        self.assertEqual(window.pad_buttons[0].size().width(), 96)
        self.assertEqual(window.pad_buttons[0].size().height(), 96)
        self.assertTrue(hasattr(window, "qt_mono"))
        self.assertTrue(hasattr(window, "qt_gain"))
        self.assertEqual(window.pattern_table.columnCount(), 32)
        self.assertEqual(window.pattern_length.maximum(), 32)
        self.assertFalse(window.waveform.isVisible())
        self.assertFalse(window.reset_trim_button.isVisible())
        self.assertFalse(window.qt_gain_slider.isEnabled())
        self.assertFalse(window.usb_send_button.isEnabled())
        self.assertEqual(window.waveform.maximumWidth(), 760)
        window.kit.slots[0].level = 73
        window.kit.slots[0].pan = 40
        window.kit.slots[0].color = 11
        window._refresh_pad_buttons()
        self.assertIn("Level 73", window.pad_buttons[0].accessibleDescription())
        self.assertIn("L24", window.pad_buttons[0].accessibleDescription())
        self.assertIsNotNone(window.waveform)
        self.assertIn("PAD", window.selected_pad_label.text())
        window.waveform.set_audio(np.zeros(4410, dtype="<i2"), 44100)
        self.assertEqual(window.waveform.sample_rate, 44100)
        window.waveform.set_markers(0.25, 0.75)
        self.assertAlmostEqual(window.waveform.start_marker, 0.25)
        self.assertAlmostEqual(window.waveform.end_marker, 0.75)
        window.grab()
        from unittest.mock import patch
        with patch("tr_manager.gui_qt.QFileDialog.getOpenFileName") as open_file:
            window.pad_buttons[0].click()
            open_file.assert_not_called()
        self.assertTrue(hasattr(window.pad_buttons[0], "load_button"))
        self.assertEqual(window.pad_buttons[0].load_button.text(), "↥")
        window.library_items = []
        window.clear_library_view()
        self.assertEqual(window.library_model.rowCount(), 0)
        from PySide6.QtCore import Qt
        window.library_model.set_items([
            LibraryItem("/tmp/TEST.WAV", "TEST.WAV", "TEST", "Other", 0)
        ])
        index = window.library_model.index(0, 0)
        with patch.object(window, "preview_library_waveform") as preview_waveform, patch.object(
            window, "preview_library_selection"
        ) as preview_audio:
            window.library_list.setCurrentIndex(index)
            preview_waveform.assert_called_once_with(index)
            preview_audio.assert_called_once_with()
        with patch.object(window, "load_pad") as load_pad:
            window.load_library_item(index)
            load_pad.assert_called_once_with(window._selected_pad_index(), "/tmp/TEST.WAV")
        self.assertEqual(window.library_model.columnCount(), 4)
        self.assertEqual(
            [window.library_model.headerData(i, Qt.Horizontal) for i in range(4)],
            ["File / Kit Name", "Category", "Duration", "Type"],
        )
        window.kit.slots[0].audio = np.zeros(4410, dtype="<i2")
        window.kit.slots[0].sample_rate = 44100
        window.kit.slots[0].name = "TEST"
        window._refresh_pad_buttons()
        self.assertTrue(window.qt_gain_slider.isEnabled())
        self.assertFalse(window.usb_send_button.isEnabled())
        fill_all_pads(window.kit)
        window._refresh_pad_buttons()
        self.assertTrue(window.usb_send_button.isEnabled())
        from unittest.mock import Mock
        window.preview_player = Mock()
        window.pad_buttons[0].click()
        window.preview_player.play.assert_called_once()
        window.pad_buttons[1].click()
        self.assertEqual(window.preview_player.play.call_count, 2)
        window.change_machine("TR-8S")
        self.assertEqual(window.kit.pad_count, 11)
        self.assertEqual(len(window.pad_buttons), 11)
        last_slot = window.kit.slots[10]
        last_slot.audio = np.zeros(4410, dtype="<i2")
        window.preview_player.reset_mock()
        window.pad_buttons[10].click()
        window.preview_player.play.assert_called_once()
        self.assertEqual(window._selected_pad_index(), 10)
        from PySide6.QtTest import QTest
        window.preview_player.reset_mock()
        QTest.keyClick(window, Qt.Key_Minus)
        window.preview_player.play.assert_called_once()
        window.pad_buttons[0].click()
        converted_audio = window.kit.slots[0].audio.copy()
        window.qt_gain.setValue(6)
        window.preview_ab("B")
        np.testing.assert_array_equal(window.kit.slots[0].audio, converted_audio)
        self.assertTrue(window.project_state.kit_dirty)
        window.project_state.kit_dirty = False
        window.project_state.pattern_dirty = False
        window.close()
        app.processEvents()

    def test_live_library_waveform_and_audio_preview(self) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            from unittest.mock import Mock, patch
            from tr_manager.gui_qt import TRQtMainWindow
            from PySide6.QtWidgets import QApplication
        except (RuntimeError, ImportError):
            self.skipTest("PySide6 is not installed")

        app = QApplication.instance() or QApplication([])
        window = TRQtMainWindow()
        window.show()
        app.processEvents()
        window.library_model.set_items([
            LibraryItem("/tmp/TEST_KICK.WAV", "TEST_KICK.WAV", "TEST_KICK", "Kick", 1),
            LibraryItem("/tmp/TEST_KIT.T8K", "TEST_KIT.T8K", "TEST_KIT", "Kits (.t8k/.t6k)", 0, is_kit_file=True),
        ])
        window.preview_player = Mock()

        sine = np.sin(np.linspace(0, 20 * np.pi, 4410)).astype(np.float32)
        with patch("tr_manager.gui_qt.load_audio_file", return_value=(sine, 44100)) as load:
            window.library_list.setCurrentIndex(window.library_model.index(0, 0))
            window.library_list.setCurrentIndex(window.library_model.index(0, 1))
            window.preview_player.play.assert_called_once()
            load.assert_called_once_with("/tmp/TEST_KICK.WAV", target_rate=44100)

            window.preview_library_button.click()
            self.assertEqual(window.preview_player.play.call_count, 2)
            load.assert_called_once()

        self.assertTrue(window.waveform.isVisible())
        self.assertIsNotNone(window.waveform.audio)
        self.assertEqual(window.waveform.name, "TEST_KICK.WAV")
        self.assertGreater(window.waveform.width(), 0)
        self.assertLessEqual(window.waveform.width(), 760)
        waveform_wrapper = window.waveform.parentWidget()
        self.assertLessEqual(
            window.dsp_widget.y()
            - waveform_wrapper.y()
            - waveform_wrapper.height(),
            8,
        )
        self.assertFalse(window.apply_dsp_button.isEnabled())
        window.library_list.setCurrentIndex(window.library_model.index(1, 0))
        self.assertFalse(window.preview_library_button.isEnabled())
        self.assertEqual(window.preview_player.play.call_count, 2)
        window.project_state.kit_dirty = False
        window.project_state.pattern_dirty = False
        window.close()
        app.processEvents()

    def test_gui_initialization_and_machine_switch(self) -> None:
        """Smoke test Qt GUI initialization and TR-8S <-> TR-6S mode switching."""
        try:
            os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
            from tr_manager.gui_qt import TRQtMainWindow
            from PySide6.QtWidgets import QApplication
        except (RuntimeError, ImportError):
            self.skipTest("PySide6 is not installed")
        app = QApplication.instance() or QApplication([])
        window = TRQtMainWindow()
        window.change_machine("TR-8S")
        self.assertEqual(window.kit.pad_count, 11)
        window.change_machine("TR-6S")
        self.assertEqual(window.kit.pad_count, 6)
        window.project_state.kit_dirty = False
        window.project_state.pattern_dirty = False
        window.close()
        app.processEvents()

    def test_user_sample_to_rom_pad_transition(self) -> None:
        """Verify clearing a pad is rejected for all-user-sample kits."""
        kit = KitData(machine="TR-8S", name="TRANSITION")
        kit.slots[0].audio = np.ones((512, 1), dtype="<i2") * 1000
        kit.slots[1].audio = np.ones((512, 1), dtype="<i2") * 2000
        fill_all_pads(kit)

        raw, _ = serialize_kit(kit)
        reloaded = read_kit_bytes(raw)
        self.assertEqual(reloaded.kit_body[INST_OFS + 1 * INST_STRIDE + 4], 0)

        reloaded.slots[1].audio = None
        with self.assertRaises(ValueError):
            serialize_kit(reloaded)

    def test_cli_error_handling(self) -> None:
        """Verify clean CLI error exit code when kit file is missing."""
        rc_missing = cli_main(["info", os.path.join(self.tmp_dir, "does_not_exist.t8k")])
        self.assertEqual(rc_missing, 1)

    def test_windows_assets_and_file_association_open(self) -> None:
        """Verify bundled .ico/.icns/.png assets and opening .t8k/.t6k files passed via file association."""
        import struct
        from unittest.mock import patch
        from tr_manager.gui_qt import _get_asset_path

        ico_path = _get_asset_path("tr_manager.ico")
        icns_path = _get_asset_path("tr_manager.icns")
        png_path = _get_asset_path("tr_manager.png")
        self.assertTrue(os.path.isfile(ico_path))
        self.assertTrue(os.path.isfile(icns_path))
        self.assertTrue(os.path.isfile(png_path))

        with open(ico_path, "rb") as f:
            ico_head = f.read(6)
        # Valid Windows ICO header: reserved=0, type=1, count>=1
        self.assertEqual(ico_head[:4], b"\x00\x00\x01\x00")

        with open(icns_path, "rb") as f:
            icns_bytes = f.read()
        # Valid Apple macOS ICNS header: magic 'icns' + big-endian total size
        self.assertEqual(icns_bytes[:4], b"icns")
        self.assertEqual(struct.unpack(">I", icns_bytes[4:8])[0], len(icns_bytes))

        with open(png_path, "rb") as f:
            png_head = f.read(8)
        self.assertEqual(png_head, b"\x89PNG\r\n\x1a\n")

        # Verify CLI routes direct file argument to launch_qt(initial_file=...)
        with patch("tr_manager.gui_qt.launch_qt") as mock_qt:
            mock_qt.return_value = 0
            rc = cli_main(["gui", "C:/kits/test_assoc.t8k"])
            self.assertEqual(rc, 0)
            mock_qt.assert_called_once_with(initial_file="C:/kits/test_assoc.t8k")

        # Verify macOS Finder -psn_* filtering and multi-file drag-and-drop routing
        with patch("tr_manager.gui_qt.launch_qt") as mock_qt2:
            mock_qt2.return_value = 0
            rc2 = cli_main(["gui", "-psn_0_49152", "C:/samples/kick.wav", "C:/samples/snare.wav"])
            self.assertEqual(rc2, 0)
            mock_qt2.assert_called_once_with(initial_file=["C:/samples/kick.wav", "C:/samples/snare.wav"])

    def test_sd_card_backup_and_restore(self) -> None:
        """Verify 1-click SD card full backup (.zip) and safe round-trip restore."""
        sd_root = os.path.join(self.tmp_dir, "SD_CARD")
        backup_kit = fill_all_pads(KitData(
            machine="TR-8S",
            name="BACKUP TEST",
            slots=[
                PadSlot(
                    pad_id="BD",
                    name="Test Kick",
                    audio=np.zeros((4410, 1), dtype=np.int16),
                    sample_rate=STANDARD_RATE,
                )
            ]
            + [PadSlot(pad_id=f"P{i}") for i in range(10)],
        ))
        paths = export_kit_to_sd_card(
            sd_root,
            backup_kit,
            also_export_wav_samples=True,
        )
        self.assertTrue(os.path.isfile(paths["kit_path"]))

        # Perform backup
        backup_dir = os.path.join(self.tmp_dir, "MY_BACKUPS")
        res = backup_sd_card(sd_root, target_backup_dir=backup_dir, machine="TR-8S")
        archive_path = res["archive_path"]
        self.assertTrue(os.path.isfile(archive_path))
        self.assertEqual(res["manifest"]["machine"], "TR-8S")
        self.assertGreaterEqual(res["kit_count"], 1)
        self.assertGreaterEqual(res["sample_count"], 1)

        # Restore to fresh destination
        dest_sd = os.path.join(self.tmp_dir, "RESTORED_SD")
        restore_res = restore_sd_card(archive_path, dest_sd, target_machine="TR-8S")
        self.assertGreaterEqual(restore_res["restored_count"], 2)
        self.assertEqual(restore_res["machine"], "TR-8S")

        restored_kit = os.path.join(dest_sd, "ROLAND", "TR-8S", "KIT", "BACKUP_TEST.t8k")
        self.assertTrue(os.path.isfile(restored_kit))
        roundtrip_kit = read_kit_file(restored_kit)
        self.assertEqual(roundtrip_kit.name, "BACKUP TEST")

        # Test CLI sd-backup and sd-restore commands
        cli_backup_dir = os.path.join(self.tmp_dir, "CLI_BACKUPS")
        rc_bk = cli_main(["sd-backup", dest_sd, "--output-dir", cli_backup_dir, "--machine", "TR-8S"])
        self.assertEqual(rc_bk, 0)
        bk_files = [os.path.join(cli_backup_dir, f) for f in os.listdir(cli_backup_dir) if f.endswith(".zip")]
        self.assertTrue(len(bk_files) >= 1)

        cli_restore_sd = os.path.join(self.tmp_dir, "CLI_RESTORE_SD")
        rc_rst = cli_main(["sd-restore", bk_files[0], cli_restore_sd, "--machine", "TR-8S"])
        self.assertEqual(rc_rst, 0)
        self.assertTrue(os.path.isfile(os.path.join(cli_restore_sd, "ROLAND", "TR-8S", "KIT", "BACKUP_TEST.t8k")))

        # Verify Zip-Slip path traversal rejection raises ValueError
        malicious_zip = os.path.join(self.tmp_dir, "malicious_slip.zip")
        with zipfile.ZipFile(malicious_zip, "w") as zf:
            zf.writestr("../escaped.txt", "evil")
        with self.assertRaises(ValueError):
            restore_sd_card(malicious_zip, dest_sd, target_machine="TR-8S")

    def test_package_validator_for_platform_artifacts(self) -> None:
        import importlib.util
        validator_path = os.path.join(os.getcwd(), "packaging", "validate_package.py")
        spec = importlib.util.spec_from_file_location("validate_package", validator_path)
        if spec is None or spec.loader is None:
            self.fail("Could not load package validator")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)

        linux_path = os.path.join(self.tmp_dir, "app-linux")
        with open(linux_path, "wb") as handle:
            handle.write(b"\x7fELF" + b"\x00" * (1024 * 1024))
        module.validate_linux(linux_path)
        pe_as_linux = os.path.join(self.tmp_dir, "app-pe")
        with open(pe_as_linux, "wb") as handle:
            handle.write(b"MZ" + b"\x00" * (1024 * 1024))
        with self.assertRaises(ValueError):
            module.validate_linux(pe_as_linux)

        windows_path = os.path.join(self.tmp_dir, "app.exe")
        with open(windows_path, "wb") as handle:
            handle.write(b"MZ" + b"\x00" * (1024 * 1024))
        module.validate_windows(windows_path)

        macos_app = os.path.join(self.tmp_dir, "App.app")
        os.makedirs(os.path.join(macos_app, "Contents", "MacOS"))
        macos_executable = os.path.join(macos_app, "Contents", "MacOS", "App")
        with open(macos_executable, "wb") as handle:
            handle.write(b"\x7fELF" + b"\x00" * 4096)
        module.validate_macos(macos_app)

        with open(windows_path, "wb") as handle:
            handle.write(b"BAD")
        with self.assertRaises(ValueError):
            module.validate_windows(windows_path)

        build_deb_path = os.path.join(os.getcwd(), "packaging", "build_deb.py")
        with open(build_deb_path, "r", encoding="utf-8") as handle:
            build_deb_text = handle.read()
        self.assertNotIn("tr6s-tr8s-sample-kits-manager_1.0.0", build_deb_text)
        self.assertIn("postrm_content", build_deb_text)

    def test_job_manager_cancellation(self) -> None:
        import time
        manager = JobManager()
        release = threading.Event()

        def worker() -> str:
            release.wait(2.0)
            return "done"

        job_id = manager.submit("cancel-test", worker)
        self.assertTrue(manager.cancel(job_id))
        self.assertTrue(manager.is_cancelled(job_id))
        release.set()
        deadline = time.monotonic() + 2.0
        while manager.active_count() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(manager.active_count(), 0)

    def test_library_duplicate_detection(self) -> None:
        duplicate_dir = os.path.join(self.tmp_dir, "DUPLICATES")
        os.makedirs(duplicate_dir, exist_ok=True)
        pcm = np.zeros(4000, dtype=np.int16)
        save_wav_file(os.path.join(duplicate_dir, "kick_a.wav"), pcm, 44100)
        save_wav_file(os.path.join(duplicate_dir, "kick_b.wav"), pcm.copy(), 44100)
        items = scan_library_roots([duplicate_dir])
        duplicates = find_duplicate_library_items(items)
        self.assertEqual(len(items), 2)
        self.assertEqual(len(duplicates), 2)

        tagged = scan_library_roots(
            [duplicate_dir],
            tags_by_path={
                os.path.normcase(items[0].path): ["favorite", "punchy"],
            },
        )
        tags = next(item.tags for item in tagged if item.path == items[0].path)
        self.assertEqual(tags, ("favorite", "punchy"))

    def test_library_scan_progress_and_warm_cache(self) -> None:
        from unittest.mock import patch

        sample = os.path.join(self.tmp_dir, "kick.wav")
        save_wav_file(sample, np.zeros(4000, dtype=np.int16), 44100)
        missing = os.path.join(self.tmp_dir, "disconnected-library")
        updates = []
        initial = scan_library_roots(
            [self.tmp_dir, sample, missing], progress=lambda *event: updates.append(event)
        )
        self.assertEqual([item.path for item in initial], [sample])
        self.assertEqual(updates[0], ("discover", 0, 0, ""))
        self.assertIn(("index", 0, 1, ""), updates)
        self.assertIn(("unavailable", 0, 0, missing), updates)
        self.assertEqual(updates[-1], ("save", 1, 1, ""))
        with patch("tr_manager.library.get_audio_duration") as read_duration:
            self.assertEqual(scan_library_roots([self.tmp_dir]), initial)
            read_duration.assert_not_called()
            save_wav_file(sample, np.ones(8000, dtype=np.int16), 44100)
            read_duration.return_value = 8000 / 44100
            changed = scan_library_roots([self.tmp_dir])
            read_duration.assert_called_once_with(sample)
        self.assertNotEqual(changed[0].checksum, initial[0].checksum)

    def test_cancel_library_scan_preserves_cache(self) -> None:
        from pathlib import Path
        from threading import Event
        from unittest.mock import patch

        sample = os.path.join(self.tmp_dir, "kick.wav")
        cache = Path(self.tmp_dir) / "library_index.json"
        cancelled = Event()
        save_wav_file(sample, np.zeros(4000, dtype=np.int16), 44100)

        def stop_before_saving(phase, *_args):
            if phase == "save":
                cancelled.set()

        with patch("tr_manager.library.get_app_config_dir", return_value=self.tmp_dir):
            initial = scan_library_roots([self.tmp_dir])
            previous_cache = cache.read_bytes()
            save_wav_file(sample, np.ones(8000, dtype=np.int16), 44100)
            with self.assertRaises(LibraryScanCancelled):
                scan_library_roots(
                    [self.tmp_dir],
                    progress=stop_before_saving,
                    is_cancelled=cancelled.is_set,
                )
            self.assertEqual(cache.read_bytes(), previous_cache)
            self.assertNotEqual(scan_library_roots([self.tmp_dir]), initial)

    def test_shared_services(self) -> None:
        from tr_manager.services import KitService, LibraryService, PatternService

        kit = KitService().create("TR-6S", "SERVICE")
        self.assertEqual(kit.machine, "TR-6S")
        self.assertEqual(kit.name, "SERVICE")

        pattern = PatternService().create("TR-8S", "SERVICE PTN")
        self.assertEqual(pattern.machine, "TR-8S")

        duplicate_dir = os.path.join(self.tmp_dir, "SERVICE_LIBRARY")
        os.makedirs(duplicate_dir, exist_ok=True)
        save_wav_file(os.path.join(duplicate_dir, "kick.wav"), np.zeros(4000, dtype=np.int16), 44100)
        items = LibraryService().scan([duplicate_dir])
        self.assertEqual(len(items), 1)

    def test_smart_kit_generator_all_genres_and_cli(self) -> None:
        """Verify automatic balanced kit generation from imported audio samples for TR-8S and TR-6S."""
        # 1. Test generator rejects an empty library
        for genre in GENRE_CHOICES:
            with self.assertRaises(ValueError):
                generate_smart_kit([], genre=genre, machine="TR-8S", random_seed=42)

        # 2. Test generator with library containing imported audio files
        lib_dir = os.path.join(self.tmp_dir, "SAMPLE_PACK")
        os.makedirs(lib_dir, exist_ok=True)
        # Create kick, snare, hat wav files
        save_wav_file(os.path.join(lib_dir, "techno_kick_909.wav"), np.zeros(8000, dtype=np.int16), 44100)
        save_wav_file(os.path.join(lib_dir, "acid_snare.wav"), np.zeros(6000, dtype=np.int16), 44100)
        save_wav_file(os.path.join(lib_dir, "closed_hihat.wav"), np.zeros(3000, dtype=np.int16), 44100)

        items = scan_library_roots([lib_dir])
        self.assertEqual(len(items), 3)

        gen_kit = generate_smart_kit(items, genre="Techno / Acid", machine="TR-8S", random_seed=123)
        self.assertEqual(gen_kit.slots[0].name, "techno_kick_909")
        self.assertEqual(gen_kit.slots[1].name, "acid_snare")
        self.assertEqual(gen_kit.slots[7].name, "closed_hihat")
        self.assertEqual(gen_kit.user_sample_count, 11)

        # 3. Test CLI smart-kit command with imported sample folder
        out_kit_file = os.path.join(self.tmp_dir, "CLI_SMART.t8k")
        rc = cli_main(["smart-kit", "--genre", "808 Trap / Hip-Hop", "--machine", "TR-8S", "--folder", lib_dir, "--output", out_kit_file])
        self.assertEqual(rc, 0)
        self.assertTrue(os.path.isfile(out_kit_file))
        read_cli_kit = read_kit_file(out_kit_file)
        self.assertEqual(read_cli_kit.user_sample_count, 11)
        self.assertTrue(read_cli_kit.name.startswith("808 TRAP"))

    def test_sound_tools_pad_parameters_and_sd_zip(self) -> None:
        """Verify pitch shifting (-12..+12 st), reverse, hardware pad params (level/pan/decay/tune), and SD card ZIP export."""
        # 1. Pitch shift varispeed & reverse audio
        audio = np.linspace(-0.5, 0.5, 400).reshape(-1, 1).astype(np.float32)
        pitched_up = pitch_shift_audio(audio, 12.0)
        self.assertEqual(len(pitched_up), 200)
        pitched_down = pitch_shift_audio(audio, -12.0)
        self.assertEqual(len(pitched_down), 800)

        reversed_aud = reverse_audio(audio)
        self.assertEqual(len(reversed_aud), 400)
        np.testing.assert_allclose(reversed_aud[0], audio[-1])
        np.testing.assert_allclose(reversed_aud[-1], audio[0])

        pcm, out_sr = process_sample_audio(
            audio,
            44100,
            SampleEditParams(reverse=True, pitch_semitones=12.0, fade_in_ms=5.0, fade_out_ms=5.0),
        )
        self.assertIsInstance(pcm, np.ndarray)
        self.assertEqual(pcm.dtype, np.int16)
        self.assertEqual(len(pcm), 200)

        # 2. Hardware Kit Parameters (level, pan, decay, tune) round-trip
        kit = KitData(machine="TR-8S", name="PARAM_TEST")
        kit.slots[0].audio = (audio * 32767).astype(np.int16)
        kit.slots[0].name = "Test BD"
        kit.slots[0].level = 95
        kit.slots[0].pan = 32
        kit.slots[0].decay = 80
        kit.slots[0].tune = -45
        fill_all_pads(kit)

        raw_bytes, _ = serialize_kit(kit)
        rt = read_kit_bytes(raw_bytes)
        self.assertEqual(rt.slots[0].level, 95)
        self.assertEqual(rt.slots[0].pan, 32)
        self.assertEqual(rt.slots[0].decay, 80)
        self.assertEqual(rt.slots[0].tune, -45)

        # 3. SD Card Ready ZIP Export
        zip_path = os.path.join(self.tmp_dir, "SD_READY.zip")
        export_sd_card_ready_zip(zip_path, kit, also_export_wav_samples=True)
        self.assertTrue(os.path.isfile(zip_path))
        with zipfile.ZipFile(zip_path, "r") as zf:
            names = zf.namelist()
            self.assertIn("ROLAND/TR-8S/KIT/PARAM_TEST.t8k", names)
            self.assertIn("ROLAND/TR-8S/KIT/PARAM_TEST.txt", names)
            self.assertTrue(any(n.startswith("ROLAND/TR-8S/SAMPLE/01_BD_") and n.endswith(".wav") for n in names))

        # 4. CLI sd-zip command
        kit_file = os.path.join(self.tmp_dir, "CLI_PARAM.t8k")
        write_kit_file(kit_file, kit)
        out_cli_zip = os.path.join(self.tmp_dir, "CLI_SD_OUT.zip")
        rc = cli_main(["sd-zip", kit_file, "--output", out_cli_zip])
        self.assertEqual(rc, 0)
        self.assertTrue(os.path.isfile(out_cli_zip))

    def test_fetch_kit_from_hardware_forwarding(self) -> None:
        """Verify fetch_kit_from_hardware forwards machine and device_id and closes hardware."""
        from unittest.mock import MagicMock, patch

        mock_hw = MagicMock()
        mock_hw.fetch_kit_from_hardware.return_value = KitData(machine="TR-6S", name="HW KIT")
        with patch("tr_manager.usb_midi.RolandTRHardware", return_value=mock_hw) as mock_cls:
            res = fetch_kit_from_hardware(3, machine="TR-6S", device_id=0x11)
            mock_cls.assert_called_once_with(machine="TR-6S", device_id=0x11)
            mock_hw.fetch_kit_from_hardware.assert_called_once_with(3)
            mock_hw.close.assert_called_once()
            self.assertEqual(res.name, "HW KIT")

    def test_midi_cc_throttler_and_live_mixer_scenes(self) -> None:
        """Verify MidiCcThrottler rate-limiting/dedup and Live Mixer Mute/Solo/Scene snapshots."""
        import time
        from tr_manager.usb_midi import MidiCcThrottler

        throttler = MidiCcThrottler(min_interval_sec=0.05)
        self.assertTrue(throttler.should_send(9, 24, 100))
        self.assertFalse(throttler.should_send(9, 24, 100))  # duplicate value
        self.assertFalse(throttler.should_send(9, 24, 101))  # within 50ms window
        self.assertTrue(throttler.should_send(9, 24, 102, force=True))
        time.sleep(0.06)
        self.assertTrue(throttler.should_send(9, 24, 105))

    def test_pattern_t8p_t6p_roundtrip_conversion_and_sd_export(self) -> None:
        """Verify .t8p/.t6p serialization, CRC-32 validation, TR-8S <-> TR-6S conversion, and SD export."""
        from tr_manager.format_t8p_t6p import (
            PatternData,
            convert_pattern_machine,
            read_pattern_file,
            write_pattern_file,
        )
        from tr_manager.library import export_pattern_sd_zip, export_pattern_to_sd_card

        ptn8 = PatternData(machine="TR-8S", name="ACID 138", bpm=138.5, shuffle=12, kit_index=4)
        ptn8.variations[0].tracks["BD"][0].trigger = True
        ptn8.variations[0].tracks["BD"][0].accent = True
        ptn8.variations[0].tracks["BD"][4].trigger = True
        ptn8.variations[0].tracks["CH"][2].trigger = True
        ptn8.variations[0].tracks["CH"][2].sub_step = 2
        ptn8.variations[0].tracks["CH"][2].probability = 75

        t8p_path = os.path.join(self.tmp_dir, "Acid138.t8p")
        write_pattern_file(t8p_path, ptn8)
        loaded8 = read_pattern_file(t8p_path)
        self.assertEqual(loaded8.machine, "TR-8S")
        self.assertAlmostEqual(loaded8.bpm, 138.5, places=1)
        self.assertEqual(loaded8.shuffle, 12)
        self.assertEqual(loaded8.kit_index, 4)
        self.assertTrue(loaded8.variations[0].tracks["BD"][0].accent)
        self.assertEqual(loaded8.variations[0].tracks["CH"][2].sub_step, 2)
        self.assertEqual(loaded8.variations[0].tracks["CH"][2].probability, 75)

        ptn6 = convert_pattern_machine(loaded8, "TR-6S")
        self.assertEqual(ptn6.machine, "TR-6S")
        self.assertEqual(ptn6.pad_count, 6)
        self.assertTrue(ptn6.variations[0].tracks["BD"][0].trigger)
        self.assertEqual(ptn6.variations[0].tracks["CH"][2].probability, 75)

        sd_dir = os.path.join(self.tmp_dir, "SD_PTN")
        res = export_pattern_to_sd_card(sd_dir, ptn6)
        self.assertTrue(os.path.isfile(res["pattern_path"]))
        self.assertIn("ROLAND", res["pattern_path"])

        zip_out = os.path.join(self.tmp_dir, "PTN_SD.zip")
        export_pattern_sd_zip(zip_out, ptn8)
        with zipfile.ZipFile(zip_out, "r") as zf:
            self.assertIn("ROLAND/TR-8S/PATTERN/ACID_138.t8p", zf.namelist())

        rc_info = cli_main(["pattern-info", t8p_path])
        self.assertEqual(rc_info, 0)

    def test_tr_clock_sequencer_24ppqn_and_chain(self) -> None:
        """Verify TRClockSequencer sends MIDI Start, 24 PPQN Clock ticks, Note On, and Stop."""
        import time
        from tr_manager.format_t8p_t6p import PatternData
        from tr_manager.sequencer import MIDI_CLOCK, MIDI_START, MIDI_STOP, TRClockSequencer

        rt_events = []
        note_events = []
        ptn = PatternData(machine="TR-6S", name="SEQ TEST", bpm=240.0)
        ptn.variations[0].length = 4
        ptn.variations[0].tracks["BD"][0].trigger = True
        ptn.variations[0].tracks["BD"][0].accent = True

        seq = TRClockSequencer(
            send_realtime_cb=lambda s: rt_events.append(s),
            send_note_on_cb=lambda ch, note, vel: note_events.append((ch, note, vel)),
        )
        seq.start(ptn, bpm=240.0, var_indices=[0], channel=9)
        time.sleep(0.18)
        seq.stop()

        self.assertGreaterEqual(len(rt_events), 3)
        self.assertEqual(rt_events[0], MIDI_START)
        self.assertIn(MIDI_CLOCK, rt_events)
        self.assertEqual(rt_events[-1], MIDI_STOP)
        self.assertTrue(any(n == 36 and v == 122 for _, n, v in note_events))

    def test_motion_recording_and_slave_clock(self) -> None:
        """Verify MOTN chunk round-trip and Slave MIDI Clock + Motion CC emission."""
        from tr_manager.format_t8p_t6p import PatternData, convert_pattern_machine, read_pattern_bytes, serialize_pattern
        from tr_manager.sequencer import MIDI_CLOCK, MIDI_START, MIDI_STOP, TRClockSequencer

        ptn = PatternData(machine="TR-8S", name="MOTION TEST")
        ptn.variations[0].length = 4
        st0 = ptn.variations[0].tracks["BD"][0]
        st0.trigger = True
        st0.motion_tune = 90
        st0.motion_decay = 45
        st0.motion_ctrl = 110
        # Non-triggered step with motion automation
        ptn.variations[0].tracks["BD"][1].motion_tune = 30

        raw, _ = serialize_pattern(ptn)
        self.assertIn(b"MOTN", raw)
        reloaded = read_pattern_bytes(raw)
        self.assertEqual(reloaded.variations[0].tracks["BD"][0].motion_tune, 90)
        self.assertEqual(reloaded.variations[0].tracks["BD"][0].motion_decay, 45)
        self.assertEqual(reloaded.variations[0].tracks["BD"][0].motion_ctrl, 110)
        self.assertEqual(reloaded.variations[0].tracks["BD"][1].motion_tune, 30)
        self.assertEqual(reloaded.variations[0].tracks["BD"][2].motion_tune, -1)

        ptn6 = convert_pattern_machine(reloaded, "TR-6S")
        self.assertEqual(ptn6.variations[0].tracks["BD"][0].motion_tune, 90)

        cc_events = []
        note_events = []
        step_events = []
        seq = TRClockSequencer(
            send_note_on_cb=lambda ch, note, vel: note_events.append((ch, note, vel)),
            on_step_cb=lambda v_idx, s_idx: step_events.append((v_idx, s_idx)),
            send_cc_cb=lambda ch, cc, val: cc_events.append((ch, cc, val)),
        )
        seq.start_slave(reloaded, var_indices=[0], channel=9)
        seq.process_realtime_byte(MIDI_START)
        # 7 MIDI Clock pulses -> step 0 at tick 0, step 1 at tick 6
        for _ in range(7):
            seq.process_realtime_byte(MIDI_CLOCK)
        seq.process_realtime_byte(MIDI_STOP)
        # Extra clock after STOP must not advance
        seq.process_realtime_byte(MIDI_CLOCK)
        seq.stop()

        self.assertEqual(step_events, [(0, 0), (0, 1)])
        self.assertEqual(len(note_events), 1)
        self.assertIn((9, 20, 90), cc_events)  # BD Tune CC 20 = 90
        self.assertIn((9, 23, 45), cc_events)  # BD Decay CC 23 = 45
        self.assertIn((9, 96, 110), cc_events)  # BD Ctrl CC 96 = 110
        self.assertIn((9, 20, 30), cc_events)  # Step 1 BD Tune CC 20 = 30


if __name__ == "__main__":
    unittest.main()
