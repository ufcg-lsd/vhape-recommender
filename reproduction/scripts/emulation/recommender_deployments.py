"""Changes to the recommender Deployments, as pure functions over the Deployment dicts."""
import copy

RELEASE_INIT_CONTAINER = "wait-t"
RELEASE_IMAGE = "busybox:1.36"


def first_container(deployment):
    return deployment["spec"]["template"]["spec"]["containers"][0]


def as_new_object(deployment):
    """A Deployment read from the cluster, without the fields the API server sets, ready to be applied again."""
    deployment = copy.deepcopy(deployment)
    for key in ("uid", "resourceVersion", "creationTimestamp", "generation", "managedFields", "annotations"):
        deployment["metadata"].pop(key, None)
    deployment.pop("status", None)
    return deployment


def without_liveness_probe(deployment):
    """Without the liveness probe, which restarts a recommender whose cycle is slow."""
    deployment = as_new_object(deployment)
    first_container(deployment).pop("livenessProbe", None)
    return deployment


def with_resources(deployment, resources):
    deployment = as_new_object(deployment)
    first_container(deployment)["resources"] = copy.deepcopy(resources)
    return deployment


def held_until_release(deployment):
    """At 0 replicas, with the init container that holds the pod until the epoch second T (node clock)."""
    deployment = copy.deepcopy(deployment)
    deployment["spec"]["replicas"] = 0
    deployment["spec"]["template"]["spec"]["initContainers"] = [{
        "name": RELEASE_INIT_CONTAINER,
        "image": RELEASE_IMAGE,
        "imagePullPolicy": "IfNotPresent",
        "env": [{"name": "T", "value": "0"}],
        "command": ["sh", "-c", 'while [ "$(date +%s)" -lt "$T" ]; do sleep 0.05; done'],
    }]
    return deployment


def release_patch(release_time):
    """Strategic merge patch that starts a held Deployment at release_time (epoch seconds)."""
    return {"spec": {"replicas": 1, "template": {"spec": {"initContainers": [
        {"name": RELEASE_INIT_CONTAINER, "env": [{"name": "T", "value": str(int(release_time))}]}]}}}}
