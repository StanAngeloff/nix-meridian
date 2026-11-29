"""The status bar's widgets while the navigator is open, in place of the window list: CPU use and memory.

Read from /proc on the navigator's once-a-second wake, over the last second as GNOME System Monitor's graphs are,
and handed to tmux as text with its style markup.
Setting the option redraws every client's bar at once (tmux 3.8, whatever the status-interval),
so the bar is never more than about a second behind.

The memory widget lights up while apps are stuck waiting for memory, as they are on a thrashing machine.
Its CPU and memory figures can look ordinary then: the kernel moves memory out to swap and back,
and every app that needs a page back waits for the disk.
The share of the last second in which some task waited comes from the kernel's memory pressure counter,
/proc/pressure/memory.
"""

import time
from collections import deque
from dataclasses import dataclass

PROFILE_ICON = "\uf007"  # nf-fa-user
CPU_ICON = "\uf4bc"  # nf-oct-cpu
MEMORY_ICON = "\uefc5"  # nf-fa-memory
ICON_FG = "#6c6c6c"  # colour242
# Each widget sits on a patch a shade lighter than the bar's tint (#0c0c0c), with a cell of margin inside it.
PATCH_BG = "#161616"
VALUE_FG = "#9e9e9e"  # colour247, the status bar's text
# A value above HOT_FRACTION turns white, not the amber or red that mean working and blocked for the Claude Code dots.
HOT_FG = "#ffffff"
HOT_FRACTION = 0.75
# CPU use and memory waiting are measured over this long.
WINDOW_SECONDS = 1
CPU_FIGURE_WIDTH = len("100%")
# The memory widget is lit while some task waited for memory for this share of a second or more.
# It stays lit for MEMORY_LIT_SECONDS after the last such second, so one quiet second in a thrash does not blink it,
# then dimly lit until MEMORY_LINGER_SECONDS, so a freeze that has just ended still shows what it was.
MEMORY_WAIT_LIT_SHARE = 0.10
MEMORY_LIT_SECONDS = 3
MEMORY_LINGER_SECONDS = 10
MEMORY_LIT_BG = "#303030"
MEMORY_LINGER_BG = "#202020"
MEMORY_PRESSURE = "/proc/pressure/memory"
# Swap in use is shown from this many GiB.
SHOWN_SWAP_GIB = 0.1

GIB_IN_KIB = 1024 * 1024


def cpu_times(stat: str) -> tuple[int, int]:
    """(busy, total) jiffies across all CPUs, from /proc/stat's first line; idle and iowait count as not busy."""
    fields = [int(value) for value in stat.splitlines()[0].split()[1:]]
    idle = fields[3] + fields[4]
    return sum(fields) - idle, sum(fields)


@dataclass
class Memory:
    used: float  # GiB in use: total less what is available
    total: float
    swap: float  # GiB of swap in use


def memory(meminfo: str) -> Memory:
    values = {}
    for line in meminfo.splitlines():
        key, _, rest = line.partition(":")
        if rest.split():
            values[key] = int(rest.split()[0]) / GIB_IN_KIB
    return Memory(
        values["MemTotal"] - values["MemAvailable"],
        values["MemTotal"],
        values["SwapTotal"] - values["SwapFree"],
    )


def memory_waiting(pressure: str) -> int:
    """Microseconds since boot in which some task waited for memory: the total of /proc/pressure/memory's "some" line."""
    some = pressure.splitlines()[0]
    return int(some.rsplit("total=", 1)[1])


class Meter:
    """The share of one counter in another over the last WINDOW_SECONDS: busy jiffies in all jiffies for CPU use,
    microseconds of memory waiting in elapsed microseconds for memory."""

    def __init__(self):
        self.samples: deque[tuple[float, int, int]] = deque()

    def add(self, now: float, part: int, whole: int) -> None:
        self.samples.append((now, part, whole))
        # Keep the newest sample at least the window old, so the share always spans the whole window.
        while len(self.samples) > 2 and now - self.samples[1][0] >= WINDOW_SECONDS:
            self.samples.popleft()

    def fraction(self) -> float | None:
        """None until there are two samples to compare."""
        if len(self.samples) < 2:
            return None
        _, first_part, first_whole = self.samples[0]
        _, last_part, last_whole = self.samples[-1]
        return (last_part - first_part) / max(1, last_whole - first_whole)


class MemoryLight:
    """Whether the memory widget is lit ("lit"), dimly lit after a stall ("linger") or plain ("")."""

    def __init__(self):
        # When the last second with enough memory waiting was seen.
        self.waited_at: float | None = None

    def update(self, now: float, waiting: float | None) -> str:
        if waiting is not None and waiting >= MEMORY_WAIT_LIT_SHARE:
            self.waited_at = now
        if self.waited_at is None:
            return ""
        since = now - self.waited_at
        if since < MEMORY_LIT_SECONDS:
            return "lit"
        return "linger" if since < MEMORY_LINGER_SECONDS else ""


def value(fraction: float, text: str) -> str:
    colour = HOT_FG if fraction > HOT_FRACTION else VALUE_FG
    return f"#[fg={colour}]{text}"


def patch(content: str, background: str = PATCH_BG) -> str:
    """A widget on its patch; bg=default returns to the bar's own colour after it."""
    return f"#[bg={background}] {content} #[bg=default]"


def status_text(
    cpu: float | None, used: Memory, profile: str = "", light: str = ""
) -> str:
    """The widgets in tmux style markup, each on its own patch: the Claude Code profile of the window on screen,
    when it has one, the CPU icon and use, then the memory icon and use, and swap when in use.
    The memory patch is lit, its figure white, while apps wait for memory, and dimly lit for a while after (MemoryLight).
    """
    # The figure is right-aligned in the four cells of "100%", so the widget keeps its width and the figure ends in the
    # same column whatever the value; the widget's patch marks its edges.
    if cpu is None:
        cpu_text = f"#[fg={VALUE_FG}]" + "-%".rjust(CPU_FIGURE_WIDTH)
    else:
        cpu_text = value(cpu, f"{cpu * 100:.0f}%".rjust(CPU_FIGURE_WIDTH))
    memory_fraction = 1.0 if light == "lit" else used.used / used.total
    memory_text = value(memory_fraction, f"{used.used:4.1f}/{used.total:.0f}G")
    swap_text = (
        f"#[fg={ICON_FG}] +{used.swap:.1f}G swap" if used.swap >= SHOWN_SWAP_GIB else ""
    )
    memory_background = {"lit": MEMORY_LIT_BG, "linger": MEMORY_LINGER_BG}.get(
        light, PATCH_BG
    )
    patches = [
        patch(f"#[fg={ICON_FG}]{CPU_ICON} {cpu_text}"),
        patch(
            f"#[fg={ICON_FG}]{MEMORY_ICON} {memory_text}{swap_text}", memory_background
        ),
    ]
    if profile:
        patches.insert(
            0, patch(f"#[fg={ICON_FG}]{PROFILE_ICON} #[fg={VALUE_FG}]{profile}")
        )
    return " ".join(patches)


class Sampler:
    """What the widgets keep between the navigator's wakes: CPU use, memory waiting and the memory light."""

    def __init__(self):
        self.cpu = Meter()
        self.waiting = Meter()
        self.light = MemoryLight()

    def read(self, profile: str = "", now: float | None = None) -> str:
        """Samples /proc once more and returns the widgets' text."""
        now = time.monotonic() if now is None else now
        with open("/proc/stat") as handle:
            busy, total = cpu_times(handle.read())
        self.cpu.add(now, busy, total)
        try:
            with open(MEMORY_PRESSURE) as handle:
                self.waiting.add(now, memory_waiting(handle.read()), round(now * 1e6))
        except OSError:
            pass  # a kernel without pressure stall information: the memory widget is never lit
        light = self.light.update(now, self.waiting.fraction())
        with open("/proc/meminfo") as handle:
            return status_text(
                self.cpu.fraction(), memory(handle.read()), profile, light
            )
