"""Traffic generation, summary statistics, outputs, SVG visualizations, and benchmarks."""

from elevator_sim.analytics.experiments import run_comparison
from elevator_sim.analytics.output import write_outputs
from elevator_sim.analytics.stats import format_summary, summarize
from elevator_sim.analytics.traffic import TRAFFIC_PATTERNS, generate_requests, random_requests
from elevator_sim.analytics.viz import plot_fairness_curve, plot_pattern_comparison, plot_space_time, plot_wait_cdf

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
