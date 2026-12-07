# Recommended target over time of one workload per suite, reference vs VHAPE (4 panels in one column: CPU and
# memory of Suite 1 and Suite 2). Values are normalized: each panel is divided by the reference's peak target.
# Input: output of extract_workload_series.py.
# Usage: Rscript plot_workloads.R <workload_series.csv> <out_dir>
suppressPackageStartupMessages({ library(data.table); library(ggplot2) })
args <- commandArgs(trailingOnly = TRUE)
d <- fread(args[[1]], colClasses = list(character = "suite"))[field == "target"]; out <- args[[2]]
TITLE <- c("cpu.1" = "CPU target, Suite 1: VPA vs. VHAPE", "memory.1" = "Memory target, Suite 1: VPA vs. VHAPE",
           "cpu.2" = "CPU target, Suite 2: Tiny vs. VHAPE", "memory.2" = "Memory target, Suite 2: Tiny vs. VHAPE")
d[, panel := factor(TITLE[paste(resource, suite, sep = ".")], levels = TITLE)]
d[, side := factor(side, levels = c("Reference", "VHAPE"))]
d[, value := value / max(value[side == "Reference"]), by = panel]
setorder(d, panel, side, elapsed)
s2_start <- min(d[suite == "2", elapsed]) / 3600; s2_end <- max(d[suite == "2", elapsed]) / 3600
LEG <- c(Reference = "VPA (Suite 1) / Tiny (Suite 2)", VHAPE = "VHAPE")
g <- ggplot(d, aes(elapsed / 3600, value, colour = side, linetype = side, group = side)) +
  geom_step(linewidth = 0.4) +
  facet_wrap(~panel, ncol = 1, scales = "free") +
  # readable in black and white with overlapping curves: reference in grey, VHAPE dashed black on top
  scale_colour_manual(values = c(Reference = "grey60", VHAPE = "black"), labels = LEG) +
  scale_linetype_manual(values = c(Reference = "solid", VHAPE = "22"), labels = LEG) +
  # 48 h panels: ticks every 12 h; short Tiny workload: axis starts at the workload start, ticks every 0.1 h
  scale_x_continuous(breaks = function(l) if (diff(l) > 10) seq(0, 48, 12) else c(s2_start, seq(ceiling(s2_start * 10) / 10, s2_end + 1e-9, by = 0.1)),
                     labels = function(x) ifelse(abs(x - round(x)) < 1e-9, sprintf("%.0f", x),
                                                 ifelse(abs(x * 10 - round(x * 10)) < 1e-6, sprintf("%.1f", x), sprintf("%.2f", x)))) +
  scale_y_continuous(limits = c(0, NA), expand = expansion(mult = c(0, 0.05))) +
  labs(x = "Emulation time (h)", y = "Recommended target (fraction of peak)") +
  theme_bw(base_size = 8) +
  theme(legend.position = "top", legend.title = element_blank(), legend.margin = margin(0, 0, -4, 0),
        panel.grid.minor = element_blank(), strip.background = element_rect(fill = "grey92"), plot.margin = margin(2, 4, 2, 2))
ggsave(file.path(out, "plot_workloads.pdf"), g, width = 3.5, height = 5.0)
ggsave(file.path(out, "plot_workloads.png"), g, width = 3.5, height = 5.0, dpi = 250)
