# Suite 3: CPU (mCPU) and memory (MiB) used by the recommenders, VPA + Tiny vs a single VHAPE.
# VPA + Tiny is the sum of both pods at each sample. Values are means over fixed windows (default 5 min).
# Absolute values, same data as table_resource_usage.R.
# Input: output of recommender_usage_per_pod.R.
# Usage: Rscript plot_resource_usage.R <recommender_usage.csv> <out_dir> [window_minutes]
suppressPackageStartupMessages({
  library(data.table)
  library(ggplot2)
})

args <- commandArgs(trailingOnly = TRUE)
usage <- fread(args[[1]])
out_dir <- args[[2]]
window_minutes <- if (length(args) > 2) as.numeric(args[[3]]) else 5

vpa_plus_tiny <- usage[scenario == "VPA + Tiny", .(value = sum(value)), by = .(resource, elapsed)]
vpa_plus_tiny[, curve := "VPA + Tiny"]
vhape <- usage[scenario == "VHAPE", .(resource, elapsed, value)]
vhape[, curve := "VHAPE"]
curves <- rbind(vpa_plus_tiny, vhape)
curves[, curve := factor(curve, levels = c("VPA + Tiny", "VHAPE"))]
curves[, panel := factor(c(cpu = "CPU (mCPU)", memory = "Memory (MiB)")[resource],
                         levels = c("CPU (mCPU)", "Memory (MiB)"))]

# mean of each window; hour = start of the window
window_seconds <- window_minutes * 60
curves <- curves[, .(mean = mean(value)),
                 by = .(panel, curve, hour = floor(elapsed / window_seconds) * window_seconds / 3600)]

plot <- ggplot(curves, aes(hour, mean, colour = curve, linetype = curve)) +
  geom_line(linewidth = 0.4) +
  facet_wrap(~panel, ncol = 1, scales = "free_y") +
  scale_colour_manual(values = c("VPA + Tiny" = "grey50", VHAPE = "black")) +
  scale_linetype_manual(values = c("VPA + Tiny" = "22", VHAPE = "solid")) +
  scale_x_continuous(breaks = seq(0, 48, 12)) +
  scale_y_continuous(limits = c(0, NA), expand = expansion(mult = c(0, 0.05))) +
  labs(x = "Emulation time (h)", y = paste0("Recommender resource usage (", window_minutes, "-min mean)")) +
  theme_bw(base_size = 8) +
  theme(legend.position = "top", legend.title = element_blank(), legend.margin = margin(0, 0, -4, 0),
        panel.grid.minor = element_blank(), strip.background = element_rect(fill = "grey92"),
        plot.margin = margin(2, 4, 2, 2), legend.key.width = unit(1.2, "lines"))

ggsave(file.path(out_dir, "plot_resource_usage.pdf"), plot, width = 3.5, height = 2.8)
ggsave(file.path(out_dir, "plot_resource_usage.png"), plot, width = 3.5, height = 2.8, dpi = 250)
