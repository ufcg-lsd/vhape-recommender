"""The VerticalPodAutoscaler objects of each scenario, built as dicts."""
from typing import NamedTuple

VHAPE_OBJECT_SUFFIX = "--b"
IGNORED_NAMESPACES = {"kube-system", "monitoring"}  # as in the VHAPE watcher chart

UPSTREAM_VPA = "vpa"
UPSTREAM_VPA_HIDDEN_FROM_TINY = "vpa-hidden-from-tiny" 
TINY = "tiny"
VHAPE_WITH_VPA_POLICY = "vhape:vpa-policy"  # VHAPE, recommending with the VhapePolicy vpa-policy
VHAPE_WITH_SMA_POLICY = "vhape:sma-policy"  # VHAPE, recommending with the VhapePolicy sma-policy


class Pair(NamedTuple):
    """Suites 1 and 2: each Deployment gets two objects."""
    baseline: str  # serves <deployment>
    vhape: str  # serves <deployment>--b


class Split(NamedTuple):
    """Suite 3: each Deployment gets one object, served according to the sma-list."""
    listed: str  # serves the Deployments in the sma-list
    others: str  # serves every other Deployment


SCENARIOS = {
    "suite1": Pair(baseline=UPSTREAM_VPA, vhape=VHAPE_WITH_VPA_POLICY),
    "suite2": Pair(baseline=TINY, vhape=VHAPE_WITH_SMA_POLICY),
    "suite3-tiny-vpa": Split(listed=TINY, others=UPSTREAM_VPA_HIDDEN_FROM_TINY),
    "suite3-vhape": Split(listed=VHAPE_WITH_SMA_POLICY, others=VHAPE_WITH_VPA_POLICY),
}

RECOMMENDER_NAMES = {
    UPSTREAM_VPA: "upstream VPA",
    UPSTREAM_VPA_HIDDEN_FROM_TINY: "upstream VPA",
    TINY: "Tiny",
    VHAPE_WITH_VPA_POLICY: "VHAPE with vpa-policy",
    VHAPE_WITH_SMA_POLICY: "VHAPE with sma-policy",
}


def description(scenario):
    """One line saying who serves the objects of a scenario."""
    served_by = SCENARIOS[scenario]
    if isinstance(served_by, Pair):
        return f"{RECOMMENDER_NAMES[served_by.baseline]} (A) and {RECOMMENDER_NAMES[served_by.vhape]} (B)"
    return (f"{RECOMMENDER_NAMES[served_by.listed]} for the Deployments of the sma-list, "
            f"{RECOMMENDER_NAMES[served_by.others]} for the others")


def vpa_object(namespace, name, deployment, uid, recommender):
    """An object with updateMode Off for a Deployment, served by recommender. The Deployment owns it, so Kubernetes
    deletes it with the Deployment."""
    metadata = {
        "name": name,
        "namespace": namespace,
        "ownerReferences": [{"apiVersion": "apps/v1", "kind": "Deployment", "name": deployment, "uid": uid,
                             "controller": True}],
    }
    spec = {
        "targetRef": {"apiVersion": "apps/v1", "kind": "Deployment", "name": deployment},
        "updatePolicy": {"updateMode": "Off"},
        "resourcePolicy": {"containerPolicies": [{"containerName": "*", "controlledValues": "RequestsOnly"}]},
    }
    if recommender == UPSTREAM_VPA_HIDDEN_FROM_TINY:
        metadata["annotations"] = {"vhape/policy": "vpa-policy"}  # Tiny skips it; the upstream VPA ignores it
    elif recommender == TINY:
        spec["recommenders"] = [{"name": TINY}]
    elif recommender.startswith("vhape:"):
        # the labels and annotation the VHAPE watcher gives the objects it creates
        metadata["labels"] = {"app.kubernetes.io/managed-by": "vhape-watcher",
                              "autoscaling.vhape.io/recommender": "vhape-recommender"}
        metadata["annotations"] = {"vhape/policy": recommender.removeprefix("vhape:")}
        spec["recommenders"] = [{"name": "vhape-recommender"}]
    return {"apiVersion": "autoscaling.k8s.io/v1", "kind": "VerticalPodAutoscaler", "metadata": metadata, "spec": spec}


def objects_of_deployment(scenario, namespace, deployment, uid, sma_list):
    """The objects a Deployment gets in a scenario; sma_list is a set of "<namespace>/<deployment>"."""
    served_by = SCENARIOS[scenario]
    if isinstance(served_by, Pair):
        return [vpa_object(namespace, deployment, deployment, uid, served_by.baseline),
                vpa_object(namespace, deployment + VHAPE_OBJECT_SUFFIX, deployment, uid, served_by.vhape)]
    listed = f"{namespace}/{deployment}" in sma_list
    return [vpa_object(namespace, deployment, deployment, uid, served_by.listed if listed else served_by.others)]


def missing_objects(scenario, deployments, existing_objects, sma_list=frozenset()):
    """The objects still to create: those of each Deployment outside IGNORED_NAMESPACES that are not yet among
    existing_objects. deployments are (namespace, name, uid); existing_objects are (namespace, name)."""
    missing = []
    for namespace, deployment, uid in deployments:
        if namespace in IGNORED_NAMESPACES:
            continue
        for item in objects_of_deployment(scenario, namespace, deployment, uid, sma_list):
            if (namespace, item["metadata"]["name"]) not in existing_objects:
                missing.append(item)
    return missing
