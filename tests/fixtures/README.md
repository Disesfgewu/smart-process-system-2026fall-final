# Test Fixtures

## `tl_caxton_sample.parquet`

- **Source**: [cemag/tl-caxton](https://huggingface.co/datasets/cemag/tl-caxton) (`data/validation-00000-of-00001.parquet`), derived from CAXTON (arXiv:2506.08462).
- **License**: MIT License.
- **Sampling Method**:
  1. Deduplicated rows from `validation-00000-of-00001.parquet` by image byte `sha256`.
  2. Partitioned by `flow_rate` into `good` (`90 <= flow_rate <= 110`), `over` (`flow_rate > 110`), and `under` (`flow_rate < 90`), sorting each partition by `sha256`.
  3. Sampled deterministically with `random.Random(42)`: 10 `good`, 10 `over`, and 4 `under` rows (24 rows total), preserving original PyArrow schema and raw image bytes byte-for-byte via `table.take(...)`.
- **Usage**: Offline unit and integration tests for `src.services.vision` and `src.services.seeding` (including arranging fixture images into a temporary MVTec LOCO directory layout; no MVTec LOCO images are committed to the repository).
