# Suite 3: CPU and memory usage of each recommender pod, from the Klue output of the two runs
# (separates vpa-recommender and tiny-recommender in the VPA + Tiny scenario).
# CPU in mCPU (rate of the cumulative CPU-seconds counter between samples), memory in MiB (working set);
# elapsed = seconds since the first collection instant of the run.
# Usage: Rscript recommender_usage_per_pod.R <vpa_tiny_run_dir> <vhape_run_dir> <out.csv>
suppressPackageStartupMessages(library(data.table))

RECOMMENDER_PATTERN <- "recommender"
BYTES_PER_MIB <- 1024^2

# Reads selected columns of a Klue CSV.
read_columns <- function(dir, file, columns) {
  path <- file.path(dir, file)
  if (!file.exists(path)) stop("File not found: ", path, call. = FALSE)
  fread(path, select = columns, integer64 = "double", showProgress = FALSE)
}

# Reads a cAdvisor usage CSV. Its header has two columns fewer than almost all rows (exported_namespace and
# exported_pod, added by KWOK to emulated pods, right after "endpoint"); the few rows in the header's format
# come only from the first scrape and are dropped.
read_usage <- function(dir, file, columns) {
  path <- file.path(dir, file)
  if (!file.exists(path)) stop("File not found: ", path, call. = FALSE)
  header <- names(fread(path, nrows = 0L))
  header[duplicated(header)] <- paste0(header[duplicated(header)], "_dup")
  endpoint_position <- match("endpoint", header)
  if (is.na(endpoint_position)) stop(file, " has no endpoint column", call. = FALSE)
  if (!"exported_namespace" %in% header) {
    header <- append(header, c("exported_namespace", "exported_pod"), after = endpoint_position)
  }
  missing <- setdiff(columns, header)
  if (length(missing) > 0) stop(file, " is missing columns: ", paste(missing, collapse = ", "), call. = FALSE)
  # keep only the rows with the full number of fields
  command <- sprintf("awk -F, 'NR > 1 && NF == %d' %s", length(header), shQuote(path))
  fread(cmd = command, header = FALSE, sep = ",", select = match(columns, header), col.names = columns,
        integer64 = "double",
        colClasses = list(character = setdiff(columns, c("timestamp", "value"))),
        showProgress = FALSE)
}

# Start of the emulation: first collection instant of the requests file.
emulation_start <- function(dir) {
  min(read_columns(dir, "kube_pod_container_resource_requests.csv", "timestamp")$timestamp, na.rm = TRUE)
}

# Usage per recommender pod and collection instant.
recommender_usage <- function(dir) {
  start <- emulation_start(dir)

  cpu <- read_usage(dir, "container_cpu_usage_seconds_total.csv",
                    c("timestamp", "value", "namespace", "pod", "container"))
  cpu <- cpu[grepl(RECOMMENDER_PATTERN, pod) & container != "" & container != "POD"]
  cpu <- cpu[, .(value = max(value)), by = .(timestamp, namespace, pod, container)]
  setorder(cpu, namespace, pod, container, timestamp)
  cpu[, `:=`(delta_value = value - shift(value), delta_time = timestamp - shift(timestamp)),
      by = .(namespace, pod, container)]
  cpu <- cpu[!is.na(delta_time) & delta_time > 0 & delta_value >= 0,
             .(timestamp, pod, value = delta_value / delta_time * 1000)]

  memory <- read_usage(dir, "container_memory_working_set_bytes.csv",
                       c("timestamp", "value", "namespace", "pod", "container"))
  memory <- memory[grepl(RECOMMENDER_PATTERN, pod) & container != "" & container != "POD"]
  memory <- memory[, .(value = max(value) / BYTES_PER_MIB), by = .(timestamp, pod, container)]
  memory <- memory[, .(value = sum(value)), by = .(timestamp, pod)]

  usage <- rbind(cpu[, resource := "cpu"], memory[, resource := "memory"])
  usage[, elapsed := timestamp - start]
  usage[elapsed >= 0]
}

args <- commandArgs(trailingOnly = TRUE)
vpa_tiny <- recommender_usage(args[[1]])
vpa_tiny[, scenario := "VPA + Tiny"]
vhape <- recommender_usage(args[[2]])
vhape[, scenario := "VHAPE"]

usage <- rbind(vpa_tiny, vhape)
usage[, recommender := sub("-[a-z0-9]+-[a-z0-9]+$", "", pod)]  # pod name without the ReplicaSet and pod suffixes
fwrite(usage[, .(scenario, recommender, pod, resource, elapsed, value)], args[[3]])
print(usage[, .(mean = mean(value), max = max(value)), by = .(scenario, recommender, resource)])
