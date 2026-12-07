# Sum of the targets of all active workloads over time, reference vs VHAPE.
# Three panels in one column: CPU and memory of Suite 1, CPU of Suite 2.
# Values are normalized: each panel is divided by the reference's peak.
# Input: output of extract_cluster_total.py.
# Usage: Rscript plot_cluster.R <cluster_total.csv> <out_dir>
suppressPackageStartupMessages({
  library(data.table)
  library(ggplot2)
})

args <- commandArgs(trailingOnly = TRUE)
totals <- fread(args[[1]], colClasses = list(character = "suite"))
totals <- totals[field == "target" & !(suite == "2" & resource == "memory")]
out_dir <- args[[2]]

PANEL_TITLES <- c(
  "cpu.1"    = "CPU, Suite 1 (VPA)",
  "memory.1" = "Memory, Suite 1 (VPA)",
  "cpu.2"    = "CPU, Suite 2 (Tiny)"
)

totals[, panel := factor(PANEL_TITLES[paste(resource, suite, sep = ".")], levels = PANEL_TITLES)]
totals[, side := factor(side, levels = c("Reference", "VHAPE"))]
totals[, value := value / max(value[side == "Reference"]), by = panel]

plot <- ggplot(totals, aes(elapsed / 3600, value, colour = side, linetype = side, group = side)) +
  geom_line(linewidth = 0.4) +
  facet_wrap(~panel, ncol = 1, scales = "free_y") +
  # readable in black and white with overlapping curves: reference in grey, VHAPE dashed black on top
  scale_colour_manual(values = c(Reference = "grey60", VHAPE = "black")) +
  scale_linetype_manual(values = c(Reference = "solid", VHAPE = "22")) +
  scale_x_continuous(breaks = seq(0, 48, 12)) +
  scale_y_continuous(limits = c(0, NA), expand = expansion(mult = c(0, 0.05))) +
  labs(x = "Emulation time (h)", y = "Sum of active targets (fraction of peak)") +
  theme_bw(base_size = 8) +
  theme(legend.position = "top", legend.title = element_blank(), legend.margin = margin(0, 0, -4, 0),
        panel.grid.minor = element_blank(), strip.background = element_rect(fill = "grey92"),
        plot.margin = margin(2, 4, 2, 2))

ggsave(file.path(out_dir, "plot_cluster.pdf"), plot, width = 3.5, height = 3.9)
ggsave(file.path(out_dir, "plot_cluster.png"), plot, width = 3.5, height = 3.9, dpi = 250)
