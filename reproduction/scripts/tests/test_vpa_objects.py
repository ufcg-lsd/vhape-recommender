import vpa_objects as v


def test_vpa_object_has_update_mode_off():
    assert v.vpa_object("ns", "dep", "dep", "u", "vpa")["spec"]["updatePolicy"] == {"updateMode": "Off"}


def test_vpa_object_is_owned_by_its_deployment():
    owner = v.vpa_object("ns", "dep--b", "dep", "u", "vpa")["metadata"]["ownerReferences"][0]
    assert (owner["name"], owner["uid"]) == ("dep", "u")


def test_vpa_object_for_upstream_vpa_lists_no_recommender():
    assert "recommenders" not in v.vpa_object("ns", "dep", "dep", "u", "vpa")["spec"]


def test_vpa_object_for_tiny_lists_tiny():
    assert v.vpa_object("ns", "dep", "dep", "u", "tiny")["spec"]["recommenders"] == [{"name": "tiny"}]


def test_vpa_object_hidden_from_tiny_has_policy_annotation():
    metadata = v.vpa_object("ns", "dep", "dep", "u", "vpa-hidden-from-tiny")["metadata"]
    assert metadata["annotations"] == {"vhape/policy": "vpa-policy"}


def test_vpa_object_for_vhape_names_its_policy():
    metadata = v.vpa_object("ns", "dep", "dep", "u", "vhape:sma-policy")["metadata"]
    assert metadata["annotations"] == {"vhape/policy": "sma-policy"}


def test_vpa_object_for_vhape_lists_vhape():
    spec = v.vpa_object("ns", "dep", "dep", "u", "vhape:sma-policy")["spec"]
    assert spec["recommenders"] == [{"name": "vhape-recommender"}]


def test_paired_scenario_gives_two_objects():
    names = [item["metadata"]["name"] for item in v.objects_of_deployment("suite1", "ns", "dep", "u", set())]
    assert names == ["dep", "dep--b"]


def test_suite3_listed_deployment_goes_to_its_recommender():
    item, = v.objects_of_deployment("suite3-vhape", "ns", "fn", "u", {"ns/fn"})
    assert item["metadata"]["annotations"]["vhape/policy"] == "sma-policy"


def test_suite3_other_deployment_goes_to_the_other_recommender():
    item, = v.objects_of_deployment("suite3-vhape", "ns", "web", "u", {"ns/fn"})
    assert item["metadata"]["annotations"]["vhape/policy"] == "vpa-policy"


def test_missing_objects_skips_existing_ones():
    missing = v.missing_objects("suite1", [("ns", "dep", "u")], {("ns", "dep")})
    assert [item["metadata"]["name"] for item in missing] == ["dep--b"]


def test_missing_objects_skips_ignored_namespaces():
    assert v.missing_objects("suite1", [("kube-system", "coredns", "u")], set()) == []


def test_description_of_paired_scenario_names_both_sides():
    assert v.description("suite2") == "Tiny (A) and VHAPE with sma-policy (B)"


def test_description_of_split_scenario_names_who_serves_the_sma_list():
    assert v.description("suite3-tiny-vpa") == ("Tiny for the Deployments of the sma-list, "
                                                "upstream VPA for the others")
