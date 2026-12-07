import recommender_deployments as d


def recommender_deployment():
    return {
        "metadata": {"name": "vpa-recommender", "uid": "u", "resourceVersion": "7", "labels": {"app": "vpa-recommender"}},
        "spec": {"replicas": 1, "selector": {"matchLabels": {"app": "vpa-recommender"}},
                 "template": {"metadata": {"labels": {"app": "vpa-recommender"}},
                              "spec": {"containers": [{"name": "recommender", "args": ["--v=4"],
                                                       "livenessProbe": {"httpGet": {}}}]}}},
        "status": {"replicas": 1},
    }


def test_as_new_object_drops_server_fields():
    deployment = d.as_new_object(recommender_deployment())
    assert ("resourceVersion" not in deployment["metadata"], "status" not in deployment) == (True, True)


def test_without_liveness_probe():
    assert "livenessProbe" not in d.first_container(d.without_liveness_probe(recommender_deployment()))


def test_with_resources():
    resources = {"requests": {"cpu": "500m", "memory": "1Gi"}}
    assert d.first_container(d.with_resources(recommender_deployment(), resources))["resources"] == resources


def test_held_until_release_has_no_replicas():
    assert d.held_until_release(recommender_deployment())["spec"]["replicas"] == 0


def test_held_until_release_adds_the_release_init_container():
    init_containers = d.held_until_release(recommender_deployment())["spec"]["template"]["spec"]["initContainers"]
    assert [container["name"] for container in init_containers] == [d.RELEASE_INIT_CONTAINER]


def test_held_until_release_leaves_its_input_unchanged():
    deployment = recommender_deployment()
    d.held_until_release(deployment)
    assert deployment["spec"]["replicas"] == 1


def test_release_patch_sets_release_time():
    init_container = d.release_patch(1234.9)["spec"]["template"]["spec"]["initContainers"][0]
    assert init_container["env"] == [{"name": "T", "value": "1234"}]


def test_release_patch_scales_to_one():
    assert d.release_patch(0)["spec"]["replicas"] == 1
