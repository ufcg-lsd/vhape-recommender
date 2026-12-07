import pytest

import compare_usage as u

POD_SLICE = "/kubepods.slice/kubepods-burstable.slice/kubepods-burstable-pod1234.slice"


def row(timestamp, value, pod="vhape-recommender-c5855b699-2qt6r", namespace="kube-system", cgroup=POD_SLICE):
    """A row in the short format of Klue (no container label); the pod and namespace sit at the end."""
    return ["container_cpu_usage_seconds_total", str(timestamp), str(value), "container_cpu_usage_seconds_total",
            "total", "https-metrics", cgroup, "192.168.49.2:10250", "kubelet", "/metrics/cadvisor", namespace,
            "minikube", pod, "kubelet"]


def test_deployment_of_removes_replicaset_and_pod_suffixes():
    assert u.deployment_of("vhape-recommender-c5855b699-2qt6r") == "vhape-recommender"


def test_recommender_sample_reads_recommender_timestamp_and_value():
    assert u.recommender_sample(row(100, 2.5)) == ("vhape-recommender", 100.0, 2.5)


def test_recommender_sample_reads_rows_with_extra_labels():
    fields = row(100, 2.5)
    fields[4:4] = ["", "", ""]  # container, exported_namespace and exported_pod, present in other rows
    assert u.recommender_sample(fields) == ("vhape-recommender", 100.0, 2.5)


def test_recommender_sample_skips_other_pods():
    assert u.recommender_sample(row(100, 2.5, pod="coredns-668d6bf9bc-x7k2p")) is None


def test_recommender_sample_skips_other_namespaces():
    assert u.recommender_sample(row(100, 2.5, namespace="tenant-a")) is None


def test_recommender_sample_skips_container_series():
    assert u.recommender_sample(row(100, 2.5, cgroup=POD_SLICE + "/cri-containerd-abc.scope")) is None


def test_series_by_recommender_drops_samples_before_t0():
    series = u.series_by_recommender([row(90, 1.0), row(120, 2.0)], t0=100)
    assert series == {"vhape-recommender": [(120.0, 2.0)]}


def test_cpu_rates_in_millicores():
    assert u.cpu_rates([(0, 1.0), (30, 1.6)]) == [(30, pytest.approx(20.0))]


def test_cpu_rates_skip_counter_reset():
    assert u.cpu_rates([(0, 5.0), (30, 0.2)]) == []


def test_in_mib():
    assert u.in_mib([(0, 3 * 2**20)]) == [(0, 3.0)]


def test_summed_adds_values_at_common_timestamps():
    assert u.summed([(0, 1.0), (30, 2.0)], [(30, 5.0), (60, 1.0)]) == [(30, 7.0)]


def test_statistics_of_gives_mean_p95_and_max():
    samples = [(t, float(t)) for t in range(1, 21)]
    assert u.statistics_of(samples) == (10.5, 20.0, 20.0)


def test_reduction_percent():
    assert u.reduction_percent(40.0, 10.0) == 75.0
