import collector as c


def vpa_list(target_cpu):
    return {"items": [{"metadata": {"namespace": "ns", "name": "dep"},
                       "status": {"recommendation": {"containerRecommendations": [
                           {"containerName": "c", "target": {"cpu": target_cpu, "memory": "1Mi"}}]}}}]}


def test_recommendations_key_by_container():
    (key, _), = c.recommendations(vpa_list("25m"))
    assert key == ("ns", "dep", "c")


def test_recommendations_leave_missing_bounds_empty():
    (_, recommendation), = c.recommendations(vpa_list("25m"))
    assert recommendation == ("25m", "1Mi", "", "", "", "", "", "")


def test_object_without_recommendation_has_none():
    assert c.recommendations({"items": [{"metadata": {"namespace": "ns", "name": "dep"}}]}) == []


def test_changes_include_first_recommendation():
    assert len(c.changes(c.recommendations(vpa_list("25m")), {})) == 1


def test_changes_skip_same_recommendation():
    last = {}
    c.changes(c.recommendations(vpa_list("25m")), last)
    assert c.changes(c.recommendations(vpa_list("25m")), last) == []


def test_changes_include_changed_recommendation():
    last = {}
    c.changes(c.recommendations(vpa_list("25m")), last)
    assert len(c.changes(c.recommendations(vpa_list("30m")), last)) == 1
