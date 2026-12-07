# Suite 3: CPU and memory usage of each recommender pod, from the Klue output of the two runs
# (separates vpa-recommender and tiny-recommender in the VPA + Tiny scenario).
# Uses consumo_recommenders() from the external analysis script core_paper.R (not included), unchanged.
# Usage: Rscript recommender_usage_per_pod.R <dir_with_core_paper.R> <vpa_tiny_run_dir> <vhape_run_dir> <out.csv>
args <- commandArgs(trailingOnly = TRUE)
source(file.path(args[[1]], "core_paper.R"))

vpa_tiny <- consumo_recommenders(args[[2]], "VPA + Tiny")$por_pod
vpa_tiny[, scenario := "VPA + Tiny"]
vhape <- consumo_recommenders(args[[3]], "VHAPE")$por_pod
vhape[, scenario := "VHAPE"]

usage <- rbind(vpa_tiny, vhape, fill = TRUE)
usage[, recommender := sub("-[a-z0-9]+-[a-z0-9]+$", "", pod)]  # pod name without the ReplicaSet and pod suffixes
fwrite(usage[, .(scenario, recommender, pod, resource, elapsed, value = valor)], args[[4]])
print(usage[, .(mean = mean(valor), max = max(valor)), by = .(scenario, recommender, resource)])
