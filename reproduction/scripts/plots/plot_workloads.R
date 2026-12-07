# Recommended target over time of one workload per suite, reference vs VHAPE.
# Four panels in one column: CPU and memory of Suite 1 and of Suite 2.
# Values are normalized: each panel is divided by the reference's peak target.
# Input: output of extract_workload_series.py.
# Usage: Rscript plot_workloads.R <workload_series.csv> <out_dir>
suppressPackageStartupMessages({
  library(data.table)
  library(ggplot2)
})

args <- commandArgs(trailingOnly = TRUE)
series <- fread(args[[1]], colClasses = list(character = "suite"))[field == "target"]
out_dir <- args[[2]]

PANEL_TITLES <- c(
  "cpu.1"    = "CPU target, Suite 1: VPA vs. VHAPE",
  "memory.1" = "Memory target, Suite 1: VPA vs. VHAPE",
  "cpu.2"    = "CPU target, Suite 2: Tiny vs. VHAPE",
  "memory.2" = "Memory target, Suite 2: Tiny vs. VHAPE"
)
LEGEND <- c(Reference = "VPA (Suite 1) / Tiny (Suite 2)", VHAPE = "VHAPE")

series[, panel := factor(PANEL_TITLES[paste(resource, suite, sep = ".")], levels = PANEL_TITLES)]
series[, side := factor(side, levels = c("Reference", "VHAPE"))]
series[, value := value / max(value[side == "Reference"]), by = panel]
setorder(series, panel, side, elapsed)

# The Suite 2 workload is short: its x axis starts at the workload start and has ticks every 0.1 h.
# The 48 h panels have ticks every 12 h.
suite2_start <- min(series[suite == "2", elapsed]) / 3600
suite2_end <- max(series[suite == "2", elapsed]) / 3600
x_breaks <- function(limits) {
  if (diff(limits) > 10) return(seq(0, 48, 12))
  c(suite2_start, seq(ceiling(suite2_start * 10) / 10, suite2_end + 1e-9, by = 0.1))
}
x_labels <- function(x) {
  is_integer <- abs(x - round(x)) < 1e-9
  has_one_decimal <- abs(x * 10 - round(x * 10)) < 1e-6
  ifelse(is_integer, sprintf("%.0f", x), ifelse(has_one_decimal, sprintf("%.1f", x), sprintf("%.2f", x)))
}

plot <- ggplot(series, aes(elapsed / 3600, value, colour = side, linetype = side, group = side)) +
  geom_step(linewidth = 0.4) +
  facet_wrap(~panel, ncol = 1, scales = "free") +
  # readable in black and white with overlapping curves: reference in grey, VHAPE dashed black on top
  scale_colour_manual(values = c(Reference = "grey60", VHAPE = "black"), labels = LEGEND) +
  scale_linetype_manual(values = c(Reference = "solid", VHAPE = "22"), labels = LEGEND) +
  scale_x_continuous(breaks = x_breaks, labels = x_labels) +
  scale_y_continuous(limits = c(0, NA), expand = expansion(mult = c(0, 0.05))) +
  labs(x = "Emulation time (h)", y = "Recommended target (fraction of peak)") +
  theme_bw(base_size = 8) +
  theme(legend.position = "top", legend.title = element_blank(), legend.margin = margin(0, 0, -4, 0),
        panel.grid.minor = element_blank(), strip.background = element_rect(fill = "grey92"),
        plot.margin = margin(2, 4, 2, 2))

ggsave(file.path(out_dir, "plot_workloads.pdf"), plot, width = 3.5, height = 5.0)
ggsave(file.path(out_dir, "plot_workloads.png"), plot, width = 3.5, height = 5.0, dpi = 250)
