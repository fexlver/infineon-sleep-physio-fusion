#!/usr/bin/env python3
"""
Radar Signal Processing Pipeline
Processes UDP data from XENSIV BGT60TR13C radar sensor to extract heart rate and breathing rate.
"""

import socket
import struct
import numpy as np
from scipy.signal import butter, filtfilt


class RadarProcessor:
    """Processes radar data to extract vital signs."""

    def __init__(self, ip="0.0.0.0", port=9988, num_frames=300):
        self.ip = ip
        self.port = port
        self.num_frames = num_frames
        self.frame_size = 1030  # CMD(1) + FF(1) + frame_num(4) + IQ_data(1024)
        self.num_samples = 512   # Complex samples per frame
        self.socket = None

    def receive_frames(self):
        """Receive num_frames from UDP socket."""
        print(f"Waiting for {self.num_frames} frames on port {self.port}...")

        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.socket.bind((self.ip, self.port))
        self.socket.settimeout(15.0)

        frames = np.zeros((self.num_frames, self.num_samples), dtype=np.complex128)
        received = 0

        while received < self.num_frames:
            try:
                data, addr = self.socket.recvfrom(65536)
                if len(data) < 8:
                    continue

                # Parse header: CMD(1) + FF(1) + frame_num(4, little-endian)
                frame_num = struct.unpack('<I', data[2:6])[0]

                # Sample data: 512 * uint16 (2 bytes each)
                # Each uint16 is a radar sample (real-valued, float16 in C -> uint16 bytes)
                samples = np.frombuffer(data[6:], dtype=np.uint16).astype(np.float64)

                # Convert to complex (real samples, Q = 0)
                frames[received] = samples + 0j
                received += 1

                if received % 50 == 0:
                    print(f"  Received {received}/{self.num_frames} frames (from {addr})")

            except socket.timeout:
                print(f"Timeout at {received}/{self.num_frames} frames")
                break

        self.socket.close()
        print(f"Received {received} frames")
        return frames[:received]

    def range_fft(self, frames):
        """Compute Range FFT for each frame."""
        print("\n--- Range FFT ---")
        num_frames = frames.shape[0]

        window = np.hanning(self.num_samples)
        range_spectrum = np.zeros((num_frames, self.num_samples), dtype=np.complex128)

        for i in range(num_frames):
            windowed = frames[i] * window
            range_spectrum[i] = np.fft.fft(windowed)

        magnitude = np.abs(range_spectrum)
        peak_bins = np.argmax(magnitude, axis=1)

        print(f"Shape: {range_spectrum.shape}")

        # Debug: raw data statistics
        print("\n[DEBUG] Raw Data Statistics:")
        print(f"  Frame mean: {np.mean(frames):.2f}")
        print(f"  Frame std: {np.std(frames):.2f}")
        print(f"  Frame min: {np.min(frames):.2f}, max: {np.max(frames):.2f}")
        print(f"  Saturated samples (>60000): {np.sum(frames > 60000)} / {frames.size}")

        # Debug: FFT magnitude statistics
        print("\n[DEBUG] FFT Magnitude Statistics:")
        print(f"  Mean: {np.mean(magnitude):.2f}")
        print(f"  Std: {np.std(magnitude):.2f}")
        print(f"  Min: {np.min(magnitude):.2f}, max: {np.max(magnitude):.2f}")

        # Debug: peak bin distribution
        unique_peaks, counts = np.unique(peak_bins, return_counts=True)
        peak_dist = sorted(zip(unique_peaks, counts), key=lambda x: -x[1])[:10]
        print(f"\n[DEBUG] Top 10 Peak Bin Distribution:")
        for bin_idx, count in peak_dist:
            print(f"  Bin {bin_idx}: {count} frames ({count/num_frames*100:.1f}%)")

        # Debug: first 5 distance bins (first frame)
        print("\n[DEBUG] First 5 distance bins (first frame):")
        for j in range(5):
            print(f"  Bin {j}: {magnitude[0, j]:.2f}")

        return range_spectrum, magnitude, peak_bins

    def mti_filter(self, range_spectrum):
        """Apply MTI (Moving Target Indicator) using mean cancellation method."""
        print("\n--- MTI Filter (Mean Cancellation) ---")

        # range_spectrum shape: (frames, samples)
        # Mean cancellation: subtract time-averaged mean from each bin
        time_mean = np.mean(range_spectrum, axis=0)  # mean across frames for each bin
        mti_result = range_spectrum - time_mean  # broadcast: (frames, samples) - (samples,)

        mti_magnitude = np.abs(mti_result)

        print(f"Shape: {mti_result.shape}")
        print(f"Static component (time_mean) stats: mean={np.mean(np.abs(time_mean)):.2f}, std={np.std(np.abs(time_mean)):.2f}")

        # Debug: show top bins by energy after MTI
        bin_energies = np.sum(mti_magnitude, axis=0)
        top_bin_indices = np.argsort(bin_energies)[-5:][::-1]
        print(f"[DEBUG] Top 5 distance bins by energy after MTI:")
        for idx in top_bin_indices:
            print(f"  Bin {idx}: energy={bin_energies[idx]:.2f}")

        return mti_result, mti_magnitude

    def extract_phase(self, mti_result):
        """Extract phase from MTI result."""
        print("\n--- Phase Extraction ---")
        phase = np.angle(mti_result)

        num_frames = phase.shape[0]
        num_bins = phase.shape[1]
        phase_unwrapped = np.zeros_like(phase)

        for i in range(num_bins):
            phase_unwrapped[:, i] = np.unwrap(phase[:, i])

        phase_range = (np.min(phase_unwrapped), np.max(phase_unwrapped))
        phase_std = np.std(phase_unwrapped)

        print(f"Shape: {phase_unwrapped.shape}")
        print(f"Phase range: [{phase_range[0]:.2f}, {phase_range[1]:.2f}] rad")
        print(f"Phase std: {phase_std:.2f} rad")

        return phase_unwrapped

    def extract_vital_signs(self, phase, fs=30.0):
        """Extract heart rate and breathing rate from phase signal."""
        print("\n--- Vital Signs Extraction ---")

        # Design bandpass filters
        # Breathing: 0.2-0.6 Hz (12-36 breaths/min)
        # Heart rate: 0.8-2.0 Hz (48-120 bpm)

        def bandpass_filter(data, low, high, fs, order=4):
            nyq = 0.5 * fs
            low_norm = low / nyq
            high_norm = high / nyq
            b, a = butter(order, [low_norm, high_norm], btype='band')
            return filtfilt(b, a, data, axis=0)

        # Use the bin with strongest modulation
        bin_energies = np.std(np.abs(np.diff(phase, axis=0)), axis=0)
        best_bin = np.argmax(bin_energies)

        # Debug: show top 10 bins by energy
        print(f"[DEBUG] Top 10 bins by modulation energy:")
        sorted_bins = np.argsort(bin_energies)[::-1][:10]
        for i, idx in enumerate(sorted_bins):
            print(f"  {i+1}. Bin {idx}: energy={bin_energies[idx]:.2f}")

        signal = phase[:, best_bin]

        # Debug: signal statistics
        print(f"\n[DEBUG] Selected bin {best_bin} signal statistics:")
        print(f"  Mean: {np.mean(signal):.2f}, Std: {np.std(signal):.2f}")
        print(f"  Range: [{np.min(signal):.2f}, {np.max(signal):.2f}]")

        # Breathing filter (0.2-0.6 Hz)
        breath_filtered = bandpass_filter(signal, 0.2, 0.6, fs)

        # Heart rate filter (0.8-2.0 Hz)
        heart_filtered = bandpass_filter(signal, 0.8, 2.0, fs)

        def compute_frequency(signal_data, fs):
            n = len(signal_data)
            spectrum = np.fft.rfft(signal_data)
            freqs = np.fft.rfftfreq(n, 1/fs)
            magnitude = np.abs(spectrum)

            positive_freqs = freqs[1:]
            positive_mag = magnitude[1:]

            peak_idx = np.argmax(positive_mag)
            peak_freq = positive_freqs[peak_idx]

            # Debug: show spectrum in band
            return peak_freq

        breath_rate = compute_frequency(breath_filtered, fs)
        heart_rate = compute_frequency(heart_filtered, fs)

        breath_rate_bpm = breath_rate * 60
        heart_rate_bpm = heart_rate * 60

        print(f"\n[DEBUG] Breathing band (0.2-0.6 Hz) FFT:")
        breath_spectrum = np.fft.rfft(breath_filtered)
        breath_freqs = np.fft.rfftfreq(len(breath_filtered), 1/fs)
        breath_mag = np.abs(breath_spectrum)
        mask = (breath_freqs >= 0.2) & (breath_freqs <= 0.6)
        breath_in_band = breath_freqs[mask]
        breath_mag_in_band = breath_mag[mask]
        top_indices = np.argsort(breath_mag_in_band)[-5:][::-1]
        for idx in top_indices:
            print(f"  {breath_in_band[idx]:.3f} Hz -> {breath_mag_in_band[idx]:.2f}")

        print(f"\n[DEBUG] Heart rate band (0.8-2.0 Hz) FFT:")
        heart_spectrum = np.fft.rfft(heart_filtered)
        heart_freqs = np.fft.rfftfreq(len(heart_filtered), 1/fs)
        heart_mag = np.abs(heart_spectrum)
        mask = (heart_freqs >= 0.8) & (heart_freqs <= 2.0)
        heart_in_band = heart_freqs[mask]
        heart_mag_in_band = heart_mag[mask]
        top_indices = np.argsort(heart_mag_in_band)[-5:][::-1]
        for idx in top_indices:
            print(f"  {heart_in_band[idx]:.3f} Hz -> {heart_mag_in_band[idx]:.2f}")

        print(f"\nBreathing rate: {breath_rate_bpm:.1f} breaths/min (carrier: {breath_rate:.3f} Hz)")
        print(f"Heart rate: {heart_rate_bpm:.1f} bpm (carrier: {heart_rate:.3f} Hz)")

        return breath_rate_bpm, heart_rate_bpm, best_bin

    def print_results(self, range_spectrum, mti_result, phase, breath_rate, heart_rate):
        """Print final results summary."""
        print("\n" + "=" * 60)
        print("PROCESSING RESULTS SUMMARY")
        print("=" * 60)

        print("\n1. Range FFT:")
        print(f"   Shape: {range_spectrum.shape}")
        print(f"   Peak bins: {np.argmax(np.abs(range_spectrum), axis=1)[:5].tolist()}")

        print("\n2. MTI Result:")
        print(f"   Shape: {mti_result.shape}")
        print(f"   Energy: {np.sum(np.abs(mti_result)):.2f}")

        print("\n3. Phase:")
        print(f"   Shape: {phase.shape}")
        print(f"   Range: [{np.min(phase):.2f}, {np.max(phase):.2f}] rad")

        print("\n4. Vital Signs:")
        print(f"   Breathing rate: {breath_rate:.1f} breaths/min")
        print(f"   Heart rate: {heart_rate:.1f} bpm")

        # Validate reasonable ranges
        if 12 <= breath_rate <= 30:
            print(f"   [OK] Breathing rate in expected range")
        else:
            print(f"   [WARNING] Breathing rate outside typical range (12-30)")

        if 48 <= heart_rate <= 120:
            print(f"   [OK] Heart rate in expected range")
        else:
            print(f"   [WARNING] Heart rate outside typical range (48-120)")


def main():
    processor = RadarProcessor(ip="0.0.0.0", port=9988, num_frames=300)

    print("=" * 60)
    print("RADAR SIGNAL PROCESSING PIPELINE")
    print("=" * 60)

    frames = processor.receive_frames()
    if frames.shape[0] < 10:
        print("Not enough frames received")
        return

    range_spectrum, magnitude, peak_bins = processor.range_fft(frames)
    mti_result, mti_magnitude = processor.mti_filter(range_spectrum)
    phase = processor.extract_phase(mti_result)
    breath_rate, heart_rate, sig_bin = processor.extract_vital_signs(phase)

    processor.print_results(range_spectrum, mti_result, phase, breath_rate, heart_rate)


if __name__ == "__main__":
    main()