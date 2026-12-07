#!/usr/bin/env bash
# Packs a stopped run: <out_dir> plus its Klue output folder (as klue/<name>) into <out_dir>.tar.gz, checks the
# package opens and has the essential files, and writes its sha256 to <out_dir>.tar.gz.sha256. Deletes nothing.
# Usage: package_run.sh <out_dir>      Exit: 0 ok; 20 failure
set -uo pipefail
HERE=$(dirname "$(realpath "$0")")
source "$HERE/common.sh"
OUT=$(realpath -m "${1:?usage: package_run.sh <out_dir>}")
[ "$(cat "$OUT/status.txt" 2>/dev/null)" = stopped ] || { echo "$OUT is not stopped" >&2; exit 20; }
KDIR=$(cat "$OUT/klue-dir.txt"); NAME=$(basename "$KDIR")
PKG="$OUT.tar.gz"
[ -e "$PKG" ] && { echo "$PKG already exists; not overwriting" >&2; exit 20; }
log "packing into $PKG"
comp=gzip; command -v pigz >/dev/null && comp=pigz
tar -I "$comp" -cf "$PKG" -C "$(dirname "$OUT")" "$(basename "$OUT")" \
  --transform "s#^${NAME}#$(basename "$OUT")/klue/${NAME}#" -C "$(dirname "$KDIR")" "$NAME" ||
  fail "tar"
contents=$(tar -I "$comp" -tf "$PKG") || fail "package does not open"
run=$(basename "$OUT")
for file in emulation-start.txt klue-dir.txt run.log collection/metrics.csv collection/vpa.csv collection/hpa.csv \
  collection/queries.csv logs/emulation.log logs/pods-end.json; do
  grep -qx "$run/$file" <<<"$contents" || fail "package without $file"
done
grep -qxE "$run/logs/.*-recommender-continuous.log" <<<"$contents" || fail "package without a continuous recommender log"
packed_csvs=$(grep -c "^$run/klue/$NAME/.*\.csv$" <<<"$contents")
klue_csvs=$(ls "$KDIR"/*.csv | wc -l)
[ "$packed_csvs" -eq "$klue_csvs" ] || fail "package has $packed_csvs Klue CSVs, the folder has $klue_csvs"
grep -q "^$run/klue/$NAME/.*target\.csv$" <<<"$contents" || fail "package without the target CSV"
( cd "$(dirname "$PKG")" && sha256sum "$(basename "$PKG")" >"$(basename "$PKG").sha256" )
log "package ok: $(du -h "$PKG" | cut -f1), $klue_csvs Klue CSVs; sha256 $(cut -c1-16 "$PKG.sha256")"
