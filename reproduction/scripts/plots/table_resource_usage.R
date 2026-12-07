# Suite 3 table: mean, P95 and maximum of the CPU and memory used by each recommender over the samples,
# with VPA + Tiny = sum of both pods at each sample, and the reduction of VHAPE relative to VPA + Tiny.
# P95 = 95th percentile of the samples (quantile type 7). Also writes the numbers to <out>.csv.
# Input: output of recommender_usage_per_pod.R.
# Usage: Rscript table_resource_usage.R <recommender_usage.csv> <out.tex>
suppressPackageStartupMessages(library(data.table))

args <- commandArgs(trailingOnly = TRUE)
usage <- fread(args[[1]])
out_tex <- args[[2]]

RECOMMENDERS <- c("VPA", "Tiny", "VPA + Tiny", "VHAPE")
UNITS <- c(cpu = "mCPU", memory = "MiB")

usage[, name := c("vpa-recommender" = "VPA", "tiny-recommender" = "Tiny", "vhape-recommender" = "VHAPE")[recommender]]
vpa_plus_tiny <- usage[scenario == "VPA + Tiny", .(value = sum(value)), by = .(resource, elapsed)]
vpa_plus_tiny[, name := "VPA + Tiny"]
samples <- rbind(usage[, .(resource, elapsed, value, name)], vpa_plus_tiny)
setorder(samples, name, resource, elapsed)

stats <- samples[, .(mean = mean(value), p95 = quantile(value, 0.95, names = FALSE), max = max(value)),
                 by = .(resource, name)]
fwrite(stats, sub("\\.tex$", ".csv", out_tex))

stat <- function(resource_, name_, column) stats[resource == resource_ & name == name_][[column]]
reduction <- function(resource_, column) {
  sprintf("%.1f", 100 * (1 - stat(resource_, "VHAPE", column) / stat(resource_, "VPA + Tiny", column)))
}
bold <- function(text, is_bold) if (is_bold) paste0("\\textbf{", text, "}") else text
hours <- usage[, (max(elapsed) - min(elapsed)) / 3600]

lines <- c(
  sprintf(paste0("%% Suite 3: recommender resource consumption over the emulation (%.1f h). VPA + Tiny = sum of both ",
                 "pods at each instant. P95 = 95th percentile of the samples. Reduction = 1 - VHAPE / (VPA + Tiny)."), hours),
  "\\begin{tabular}{@{}llrrr@{}}",
  "\\toprule",
  "Resource & Recommender & Mean & P95 & Maximum \\\\",
  "\\midrule"
)
for (resource_ in c("cpu", "memory")) {
  if (resource_ == "memory") lines <- c(lines, "\\midrule")
  for (name_ in RECOMMENDERS) {
    is_total <- name_ %in% c("VPA + Tiny", "VHAPE")  # rows in bold
    cells <- c(
      if (is_total) name_ else paste0("\\quad ", name_),
      sprintf("%.1f %s", stat(resource_, name_, "mean"), UNITS[[resource_]]),
      sprintf("%.1f %s", stat(resource_, name_, "p95"), UNITS[[resource_]]),
      sprintf("%.1f %s", stat(resource_, name_, "max"), UNITS[[resource_]])
    )
    first_cell <- if (name_ == "VPA") (if (resource_ == "cpu") "CPU" else "Memory") else ""
    lines <- c(lines, paste0(first_cell, " & ", paste(vapply(cells, bold, "", is_bold = is_total), collapse = " & "), " \\\\"))
  }
  lines <- c(lines, sprintf(" & Reduction (\\%%) & %s & %s & %s \\\\",
                            reduction(resource_, "mean"), reduction(resource_, "p95"), reduction(resource_, "max")))
}
writeLines(c(lines, "\\bottomrule", "\\end{tabular}"), out_tex)
print(stats)
