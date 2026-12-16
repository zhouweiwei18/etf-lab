"""轻量级中美核心指数与场内外基金预测研究包。"""

from .market_data import (
    DEFAULT_MACRO_SPECS,
    DEFAULT_TARGET_SPECS,
    AssetSpec,
    align_context_index,
    fetch_all_research_data,
    fetch_asset_history,
)
from .predictor import (
    HORIZONS,
    build_feature_matrix,
    predict_at_index,
    predict_series,
)

__all__ = [
    "AssetSpec",
    "DEFAULT_MACRO_SPECS",
    "DEFAULT_TARGET_SPECS",
    "HORIZONS",
    "align_context_index",
    "build_feature_matrix",
    "fetch_all_research_data",
    "fetch_asset_history",
    "predict_at_index",
    "predict_series",
]
