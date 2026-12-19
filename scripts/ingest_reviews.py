"""python -m scripts.ingest_reviews --dry-run 으로 로컬 진단."""
import argparse
import json
from common.rag.ingestion import ingest


def main():
    parser = argparse.ArgumentParser(description='무신사 리뷰 임베딩 적재')
    parser.add_argument('--dry-run', action='store_true')
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--limit', type=int)
    group.add_argument('--per-category', type=int, help='카테고리별 샘플 리뷰 수')
    parser.add_argument('--batch-size', type=int, default=64)
    args = parser.parse_args()
    print(json.dumps(ingest(limit=args.limit, batch_size=args.batch_size, dry_run=args.dry_run, per_category=args.per_category), ensure_ascii=False))


if __name__ == '__main__':
    main()
