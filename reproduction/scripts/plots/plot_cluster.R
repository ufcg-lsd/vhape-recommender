# Sum of the targets of all active workloads over time, reference vs VHAPE (3 panels in one column: CPU and memory
# of Suite 1, CPU of Suite 2). Values are normalized: each panel is divided by the reference's peak.
# Input: output of extract_cluster_total.py.
# Usage: Rscript plot_cluster.R <cluster_total.csv> <out_dir>
suppressPackageStartupMessages({ library(data.table); library(ggplot2) })
args <- commandArgs(trailingOnly = TRUE)
ct <- fread(args[[1]], colClasses = list(character = "suite"))[field == "target" & !(suite == "2" & resource == "memory")]
out <- args[[2]]
TITLE <- c("cpu.1" = "CPU, Suite 1 (VPA)", "memory.1" = "Memory, Suite 1 (VPA)", "cpu.2" = "CPU, Suite 2 (Tiny)")
ct[, panel := factor(TITLE[paste(resource, suite, sep = ".")], levels = TITLE)]
ct[, side := factor(side, levels = c("Reference", "VHAPE"))]
ct[, value := value / max(value[side == "Reference"]), by = panel]
g <- ggplot(ct, aes(elapsed / 3600, value, colour = side, linetype = side, group = side)) +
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
        panel.grid.minor = element_blank(), strip.background = element_rect(fill = "grey92"), plot.margin = margin(2, 4, 2, 2))
ggsave(file.path(out, "plot_cluster.pdf"), g, width = 3.5, height = 3.9)
ggsave(file.path(out, "plot_cluster.png"), g, width = 3.5, height = 3.9, dpi = 250)
