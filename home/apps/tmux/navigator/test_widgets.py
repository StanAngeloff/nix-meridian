import re
import unittest

import widgets

MEMINFO = """MemTotal:       32505856 kB
MemFree:         1048576 kB
MemAvailable:   19173376 kB
SwapTotal:      33554432 kB
SwapFree:       16252928 kB
"""


class ReadTest(unittest.TestCase):
    def test_cpu_times_count_idle_and_iowait_as_not_busy(self):
        stat = "cpu  100 0 50 800 50 0 0 0 0 0\ncpu0 1 2 3 4 5 6 7 8 9 10\n"
        self.assertEqual(widgets.cpu_times(stat), (150, 1000))

    def test_memory_in_use_is_total_less_available(self):
        used = widgets.memory(MEMINFO)
        self.assertAlmostEqual(used.used, (32505856 - 19173376) / widgets.GIB_IN_KIB)
        self.assertAlmostEqual(used.total, 31.0, places=1)
        self.assertAlmostEqual(used.swap, 16.5, places=1)


PRESSURE = """some avg10=1.20 avg60=0.80 avg300=0.40 total=123456789
full avg10=0.90 avg60=0.60 avg300=0.30 total=98765432
"""


class MeterTest(unittest.TestCase):
    def test_no_figure_until_two_samples(self):
        meter = widgets.Meter()
        meter.add(0.0, 0, 0)
        self.assertIsNone(meter.fraction())

    def test_the_share_covers_the_last_second_only(self):
        meter = widgets.Meter()
        meter.add(0.0, 0, 0)
        for second in range(1, 6):
            # Fully busy for four seconds, idle in the fifth.
            busy = min(second, 4) * 100
            meter.add(float(second), busy, second * 100)
        self.assertEqual(meter.fraction(), 0.0)
        self.assertEqual(len(meter.samples), 2)

    def test_an_early_wake_still_spans_at_least_a_second(self):
        meter = widgets.Meter()
        meter.add(0.0, 0, 0)
        meter.add(1.0, 100, 100)
        meter.add(
            1.3, 100, 130
        )  # a key press woke the navigator 0.3 s after the last sample
        self.assertEqual(meter.samples[0][0], 0.0)
        self.assertAlmostEqual(meter.fraction(), 100 / 130)

    def test_memory_waiting_is_the_some_lines_total(self):
        self.assertEqual(widgets.memory_waiting(PRESSURE), 123456789)


class MemoryLightTest(unittest.TestCase):
    def test_lit_while_waiting_then_dim_then_plain(self):
        light = widgets.MemoryLight()
        self.assertEqual(light.update(0.0, 0.05), "")
        self.assertEqual(light.update(1.0, 0.30), "lit")
        self.assertEqual(light.update(3.9, 0.0), "lit")
        self.assertEqual(light.update(4.0, 0.0), "linger")
        self.assertEqual(light.update(10.9, 0.0), "linger")
        self.assertEqual(light.update(11.0, 0.0), "")

    def test_one_quiet_second_in_a_thrash_does_not_blink_it(self):
        light = widgets.MemoryLight()
        states = [light.update(float(s), w) for s, w in enumerate([0.6, 0.03, 0.5])]
        self.assertEqual(states, ["lit", "lit", "lit"])

    def test_no_reading_is_never_lit(self):
        self.assertEqual(widgets.MemoryLight().update(0.0, None), "")


class SamplerTest(unittest.TestCase):
    def test_reads_this_machine(self):
        sampler = widgets.Sampler()
        first = sampler.read("personal/2", now=0.0)
        self.assertIn(widgets.CPU_ICON + " #[fg=#9e9e9e]  -%", first)
        second = sampler.read("personal/2", now=1.0)
        self.assertIn(widgets.MEMORY_ICON, second)
        self.assertNotIn("-%", second)


class TextTest(unittest.TestCase):
    def test_icons_values_and_swap_in_use(self):
        text = widgets.status_text(0.23, widgets.memory(MEMINFO))
        self.assertIn(widgets.CPU_ICON + " #[fg=#9e9e9e] 23%", text)
        self.assertIn(widgets.MEMORY_ICON + " #[fg=#9e9e9e]12.7/31G", text)
        self.assertIn("+16.5G swap", text)

    def test_the_figure_is_right_aligned_and_the_widget_keeps_its_width(self):
        memory = widgets.Memory(used=2.0, total=31.0, swap=0.0)
        low, full = widgets.status_text(0.03, memory), widgets.status_text(1.0, memory)
        self.assertIn(widgets.CPU_ICON + " #[fg=#9e9e9e]  3%", low)
        self.assertEqual(
            low.index(widgets.MEMORY_ICON), full.index(widgets.MEMORY_ICON)
        )

    def test_each_widget_sits_on_a_lighter_patch_and_the_profile_comes_first(self):
        memory = widgets.Memory(used=2.0, total=31.0, swap=0.0)
        text = widgets.status_text(0.1, memory, profile="personal/2")
        patches = text.split("#[bg=default]")
        self.assertEqual(text.count(f"#[bg={widgets.PATCH_BG}] "), 3)
        self.assertIn(widgets.PROFILE_ICON + " #[fg=#9e9e9e]personal/2", patches[0])
        self.assertIn(widgets.CPU_ICON, patches[1])
        self.assertIn(widgets.MEMORY_ICON, patches[2])

    def test_no_profile_no_profile_widget(self):
        memory = widgets.Memory(used=2.0, total=31.0, swap=0.0)
        self.assertNotIn(widgets.PROFILE_ICON, widgets.status_text(0.1, memory))

    def test_a_high_value_turns_white(self):
        text = widgets.status_text(0.9, widgets.memory(MEMINFO))
        self.assertIn("#[fg=#ffffff] 90%", text)

    def test_the_memory_patch_lights_up_and_its_figure_turns_white(self):
        memory = widgets.Memory(used=2.0, total=31.0, swap=0.0)
        lit = widgets.status_text(0.1, memory, light="lit")
        self.assertIn(
            f"#[bg={widgets.MEMORY_LIT_BG}] #[fg={widgets.ICON_FG}]{widgets.MEMORY_ICON} #[fg=#ffffff] 2.0/31G",
            lit,
        )
        lingering = widgets.status_text(0.1, memory, light="linger")
        self.assertIn(
            f"#[bg={widgets.MEMORY_LINGER_BG}] #[fg={widgets.ICON_FG}]{widgets.MEMORY_ICON} #[fg=#9e9e9e] 2.0/31G",
            lingering,
        )

    def test_lit_or_not_the_widgets_keep_their_places(self):
        memory = widgets.Memory(used=2.0, total=31.0, swap=4.0)
        plain = widgets.status_text(0.5, memory, "personal/2")
        lit = widgets.status_text(0.5, memory, "personal/2", light="lit")
        self.assertEqual(
            re.sub(r"#\[[^\]]*\]", "", plain), re.sub(r"#\[[^\]]*\]", "", lit)
        )

    def test_no_swap_in_use_is_left_out_and_no_cpu_figure_shows_a_dash(self):
        no_swap = widgets.Memory(used=2.0, total=31.0, swap=0.0)
        text = widgets.status_text(None, no_swap)
        self.assertNotIn("swap", text)
        self.assertIn("  -%", text)


if __name__ == "__main__":
    unittest.main()
