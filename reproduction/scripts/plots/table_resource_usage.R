# Suite 3 table: mean, P95 and maximum of the CPU and memory used by each recommender over the samples, with
# VPA + Tiny = sum of both pods at each sample, and the reduction of VHAPE relative to VPA + Tiny.
# P95 = 95th percentile of the samples (quantile type 7). Also writes the numbers to <out>.csv.
# Input: output of recommender_usage_per_pod.R.
# Usage: Rscript table_resource_usage.R <recommender_usage.csv> <out.tex>
suppressPackageStartupMessages(library(data.table))
args <- commandArgs(trailingOnly = TRUE)
d <- fread(args[[1]])
d[, name := c("vpa-recommender" = "VPA", "tiny-recommender" = "Tiny", "vhape-recommender" = "VHAPE")[recommender]]
tot <- d[scenario == "VPA + Tiny", .(value = sum(value)), by = .(resource, elapsed)][, name := "VPA + Tiny"]
s <- rbind(d[, .(resource, elapsed, value, name)], tot)
setorder(s, name, resource, elapsed)
s <- s[, .(mean = mean(value), p95 = quantile(value, 0.95, names = FALSE), max = max(value)), by = .(resource, name)]
fwrite(s, sub("\\.tex$", ".csv", args[[2]]))
get <- function(r, n, c) s[resource == r & name == n][[c]]
hours <- d[, (max(elapsed) - min(elapsed)) / 3600]
unit <- c(cpu = "mCPU", memory = "MiB")
red <- function(r, c) sprintf("%.1f", 100 * (1 - get(r, "VHAPE", c) / get(r, "VPA + Tiny", c)))
bold <- function(x, b) if (b) paste0("\\textbf{", x, "}") else x
l <- c(sprintf(paste0("%% Suite 3: recommender resource consumption over the emulation (%.1f h). VPA + Tiny = sum of both ",
                      "pods at each instant. P95 = 95th percentile of the samples. Reduction = 1 - VHAPE / (VPA + Tiny)."), hours),
       "\\begin{tabular}{@{}llrrr@{}}", "\\toprule",
       "Resource & Recommender & Mean & P95 & Maximum \\\\", "\\midrule")
for (r in c("cpu", "memory")) {
  if (r == "memory") l <- c(l, "\\midrule")
  for (n in c("VPA", "Tiny", "VPA + Tiny", "VHAPE")) {
    b <- n %in% c("VPA + Tiny", "VHAPE")
    cells <- c(if (b) n else paste0("\\quad ", n), sprintf("%.1f %s", get(r, n, "mean"), unit[[r]]),
               sprintf("%.1f %s", get(r, n, "p95"), unit[[r]]), sprintf("%.1f %s", get(r, n, "max"), unit[[r]]))
    l <- c(l, paste0(if (n == "VPA") (if (r == "cpu") "CPU" else "Memory") else "", " & ",
                     paste(vapply(cells, bold, "", b = b), collapse = " & "), " \\\\"))
  }
  l <- c(l, sprintf(" & Reduction (\\%%) & %s & %s & %s \\\\", red(r, "mean"), red(r, "p95"), red(r, "max")))
}
writeLines(c(l, "\\bottomrule", "\\end{tabular}"), args[[2]])
print(s)
