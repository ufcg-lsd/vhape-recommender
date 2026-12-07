# Suite 3: CPU (mCPU) and memory (MiB) used by the recommenders, VPA + Tiny (sum of both pods at each sample) vs a
# single VHAPE, as means over fixed windows (default 5 min). Absolute values, same data as table_resource_usage.R.
# Input: output of recommender_usage_per_pod.R.
# Usage: Rscript plot_resource_usage.R <recommender_usage.csv> <out_dir> [window_minutes]
suppressPackageStartupMessages({ library(data.table); library(ggplot2) })
args <- commandArgs(trailingOnly = TRUE); out <- args[[2]]
win <- if (length(args) > 2) as.numeric(args[[3]]) else 5
u <- fread(args[[1]])
u <- rbind(u[scenario == "VPA + Tiny", .(value = sum(value)), by = .(resource, elapsed)][, curve := "VPA + Tiny"],
           u[scenario == "VHAPE", .(resource, elapsed, value)][, curve := "VHAPE"])
u[, curve := factor(curve, levels = c("VPA + Tiny", "VHAPE"))]
u[, res := factor(c(cpu = "CPU (mCPU)", memory = "Memory (MiB)")[resource], levels = c("CPU (mCPU)", "Memory (MiB)"))]
u <- u[, .(mean = mean(value)), by = .(res, curve, h = floor(elapsed / (win * 60)) * win / 60)]
g <- ggplot(u, aes(h, mean, colour = curve, linetype = curve)) +
  geom_line(linewidth = 0.4) +
  facet_wrap(~res, ncol = 1, scales = "free_y") +
  scale_colour_manual(values = c("VPA + Tiny" = "grey50", VHAPE = "black")) +
  scale_linetype_manual(values = c("VPA + Tiny" = "22", VHAPE = "solid")) +
  scale_x_continuous(breaks = seq(0, 48, 12)) +
  scale_y_continuous(limits = c(0, NA), expand = expansion(mult = c(0, 0.05))) +
  labs(x = "Emulation time (h)", y = paste0("Recommender resource usage (", win, "-min mean)")) +
  theme_bw(base_size = 8) +
  theme(legend.position = "top", legend.title = element_blank(), legend.margin = margin(0, 0, -4, 0),
        panel.grid.minor = element_blank(), strip.background = element_rect(fill = "grey92"),
        plot.margin = margin(2, 4, 2, 2), legend.key.width = unit(1.2, "lines"))
ggsave(file.path(out, "plot_resource_usage.pdf"), g, width = 3.5, height = 2.8)
ggsave(file.path(out, "plot_resource_usage.png"), g, width = 3.5, height = 2.8, dpi = 250)
