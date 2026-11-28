"""Traffic generation, summary statistics, outputs, SVG visualizations, and benchmarks."""

from .experiments import run_comparison
from .output import write_outputs
from .stats import format_summary, summarize
from .traffic import TRAFFIC_PATTERNS, generate_requests, random_requests
from .viz import plot_fairness_curve, plot_pattern_comparison, plot_space_time, plot_wait_cdf

__all__ = [
    "TRAFFIC_PATTERNS",
    "format_summary",
    "generate_requests",
    "plot_fairness_curve",
    "plot_pattern_comparison",
    "plot_space_time",
    "plot_wait_cdf",
    "random_requests",
    "run_comparison",
    "summarize",
    "write_outputs",
]
