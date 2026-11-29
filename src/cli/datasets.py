"""Dataset commands: fetch-dataset, index-images."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

from src.cli.base import Command

if TYPE_CHECKING:
    from src.container import Container


class FetchDatasetCommand(Command):
    name = "fetch-dataset"
    help = "Download MVTec LOCO categories from the Hugging Face mirror (idempotent)."

    def configure(self, parser: argparse.ArgumentParser) -> None:
        from src.services.datasets.download import MVTEC_LOCO_CATEGORIES

        parser.add_argument(
            "--dataset", default="mvtec-loco", choices=["mvtec-loco"],
            help="Catalog dataset (only mvtec-loco is downloadable).",
        )
        parser.add_argument(
            "--category", "--categories", dest="categories", nargs="+", required=True,
            choices=MVTEC_LOCO_CATEGORIES, metavar="CATEGORY",
            help=f"Categories to fetch: {', '.join(MVTEC_LOCO_CATEGORIES)}.",
        )

    def run(self, args: argparse.Namespace, container: Container) -> int:
        from src.schemas.common import SampleSplit, TrainRole
        from src.services.datasets import DatasetCatalog
        from src.services.datasets.download import fetch_mvtec_loco_category

        datasets_dir = container.settings.storage_dir / "datasets"
        budget = {"bytes": 0}
        for category in args.categories:
            summary = fetch_mvtec_loco_category(
                datasets_dir, category, budget_tracker=budget, on_progress=print
            )
            print(f"Fetched {category} into {summary.directory} ({summary.thumbnails} thumbnails)")
        catalog = DatasetCatalog(container.settings)
        records = catalog.records(args.dataset)
        print(f"Split file: {catalog.split_file(args.dataset)}")
        for category in args.categories:
            mine = [r for r in records if r.category == category]
            counts = {
                split: sum(1 for r in mine if r.split is split) for split in SampleSplit
            }
            n_cal = len(catalog.train_good(args.dataset, category, TrainRole.CALIBRATION))
            n_ref = len(catalog.train_good(args.dataset, category, TrainRole.REFERENCE))
            print(
                f"  {category}: train/good {counts[SampleSplit.TRAIN]} "
                f"(calibration {n_cal}, reference pool {n_ref}), "
                f"dev {counts[SampleSplit.DEV]}, holdout {counts[SampleSplit.HOLDOUT]}"
            )
        return 0


class IndexImagesCommand(Command):
    name = "index-images"
    help = "Embed dataset images with DINOv2-base into image_embeddings (idempotent)."

    def configure(self, parser: argparse.ArgumentParser) -> None:
        parser.add_argument(
            "--dataset", default="mvtec-loco", help="Catalog dataset (default: mvtec-loco)."
        )
        parser.add_argument("--category", help="Only this category (default: all).")

    def run(self, args: argparse.Namespace, container: Container) -> int:
        from src.core.errors import ValidationError
        from src.services.datasets import DatasetCatalog
        from src.services.datasets.embeddings import index_images
        from src.services.vision import DinoV2Encoder

        catalog = DatasetCatalog(container.settings)
        if args.category is not None and args.category not in {
            r.category for r in catalog.records(args.dataset)
        }:
            raise ValidationError(f"Unknown category for {args.dataset!r}: {args.category!r}")
        container.repo.ensure_schema()

        def _progress(done: int, total: int) -> None:
            if done % 25 == 0 or done == total:
                print(f"  embedded {done}/{total}", flush=True)

        summary = index_images(
            catalog,
            container.repo,
            DinoV2Encoder(),
            args.dataset,
            args.category,
            on_progress=_progress,
        )
        print(
            f"Indexed {summary.dataset}/{summary.category or '*'} with {summary.model_id}: "
            f"{summary.total} images ({summary.embedded} embedded, "
            f"{summary.unchanged} already up to date)"
        )
        return 0


__all__ = ["FetchDatasetCommand", "IndexImagesCommand"]
