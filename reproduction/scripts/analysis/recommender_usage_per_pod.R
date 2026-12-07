# Suite 3: CPU and memory usage of each recommender pod (separates vpa-recommender and tiny-recommender in the
# VPA + Tiny scenario), from the Klue output of the two runs. Uses consumo_recommenders() from the external
# analysis script core_paper.R (not included), unchanged.
# Usage: Rscript recommender_usage_per_pod.R <dir_with_core_paper.R> <vpa_tiny_run_dir> <vhape_run_dir> <out.csv>
args <- commandArgs(trailingOnly = TRUE)
source(file.path(args[[1]], "core_paper.R"))
a <- consumo_recommenders(args[[2]], "VPA + Tiny")$por_pod[, scenario := "VPA + Tiny"]
b <- consumo_recommenders(args[[3]], "VHAPE")$por_pod[, scenario := "VHAPE"]
r <- rbind(a, b, fill = TRUE)
r[, recommender := sub("-[a-z0-9]+-[a-z0-9]+$", "", pod)]
fwrite(r[, .(scenario, recommender, pod, resource, elapsed, value = valor)], args[[4]])
print(r[, .(mean = mean(valor), max = max(valor)), by = .(scenario, recommender, resource)])
