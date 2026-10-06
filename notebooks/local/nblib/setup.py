"""Environment setup: seed, pandas options, plot style."""

import sys
import warnings

import matplotlib.pyplot as plt
import networkx as nx
import numpy as np
import pandas as pd
from pandas.io.formats.style import Styler

try:                                    # seaborn is optional (not in .venv); only styles plots
    import seaborn as sns
except ImportError:
    sns = None

# Google colours
PAL = ["#4285F4", "#EA4335", "#FBBC04", "#34A853", "#A142F4", "#24C1E0", "#F538A0", "#5F6368"]


def setup_env(cfg):
    """Apply seed, pandas compat/options and plot style. Returns a version string."""
    if not hasattr(Styler, "map"):      # pandas < 2.1 compatibility
        Styler.map = Styler.applymap
    warnings.filterwarnings("ignore")   # hide library warning noise
    np.random.seed(cfg["seed"])         # repeatable random numbers
    pd.set_option("display.max_colwidth", 90)
    if sns:
        sns.set_theme(style="whitegrid", palette=PAL)
    plt.rcParams.update({
        "figure.dpi": 110, "axes.titleweight": "bold", "axes.titlesize": 12, "axes.labelsize": 10,
        "axes.spines.top": False, "axes.spines.right": False,
        "axes.prop_cycle": plt.cycler(color=PAL),
        "figure.titleweight": "bold", "figure.titlesize": 15,
    })
    return f"Python {sys.version.split()[0]} · pandas {pd.__version__} · networkx {nx.__version__}"
