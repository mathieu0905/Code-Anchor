#!/bin/sh
set -eu
cd "$(dirname "$0")"
mkdir -p output
run=$(mktemp -d output/demo.XXXXXX)
python -m scripts.process_repos_serial --metadata_json example/metadata.json \
  --src_root example/source --skip_checkout --graph_dir "$run/pickle" \
  --json_dir "$run/graphs" --dest_root "$run/annotated"
diff -ru -x __pycache__ example/annotated "$run/annotated"
echo "Demo passed. Inspect $run/graphs/demo.json and $run/annotated/example_demo/"
