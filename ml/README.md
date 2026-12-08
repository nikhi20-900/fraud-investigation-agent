# Machine Learning Component (Placeholder, Not Wired In)

> **Status:** stub only. Nothing here is trained, and the investigation pipeline does not call it. Risk scoring comes from the deterministic rule engine in `backend/`.

Defines machine learning models, feature engineering pipelines, and anomaly detection services.

## Overview
- `model_stubs.py`: Interface contracts and placeholder scoring functions for tabular and graph features.

## Future Phases
- Phase 3: Train supervised tabular models (XGBoost/CatBoost) on transaction velocity and behavioral features.
- Phase 4: Integrate unsupervised graph embeddings and community detection.
