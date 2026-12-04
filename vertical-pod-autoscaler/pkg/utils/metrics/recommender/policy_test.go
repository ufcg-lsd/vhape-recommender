package recommender

import (
	"encoding/json"
	"strings"
	"testing"

	"github.com/prometheus/client_golang/prometheus"
	"github.com/prometheus/client_golang/prometheus/testutil/promlint"
	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"k8s.io/apimachinery/pkg/runtime"
	"k8s.io/client-go/tools/cache"

	vhape_types "k8s.io/autoscaler/vertical-pod-autoscaler/pkg/apis/autoscaling.vhape.io/v1alpha1"
	vhape_listers "k8s.io/autoscaler/vertical-pod-autoscaler/pkg/client/listers/autoscaling.vhape.io/v1alpha1"
)

const (
	generationMetric         = "vhape_recommender_policy_generation"
	manageHPAMetric          = "vhape_recommender_policy_manage_hpa"
	heuristicParameterMetric = "vhape_recommender_policy_heuristic_parameter_info"
	ruleParameterMetric      = "vhape_recommender_policy_scaling_rule_parameter_info"
)

func raw(json string) runtime.RawExtension {
	return runtime.RawExtension{Raw: []byte(json)}
}

// emptyPolicy returns a policy with no heuristics and no scaling rules, so each
// test sets only the part of the spec it checks.
func emptyPolicy() *vhape_types.VhapePolicy {
	return &vhape_types.VhapePolicy{ObjectMeta: metav1.ObjectMeta{Name: "default"}}
}

// series is one exported series: its labels and its value.
type series struct {
	labels map[string]string
	value  float64
}

// collectSeries returns the series of one metric produced by a collector over
// the given policies.
func collectSeries(t *testing.T, metric string, policies ...*vhape_types.VhapePolicy) []series {
	t.Helper()

	indexer := cache.NewIndexer(cache.MetaNamespaceKeyFunc, cache.Indexers{})
	for _, policy := range policies {
		require.NoError(t, indexer.Add(policy))
	}
	reg := prometheus.NewRegistry()
	reg.MustRegister(newPolicyCollector(vhape_listers.NewVhapePolicyLister(indexer)))

	families, err := reg.Gather()
	require.NoError(t, err)

	result := []series{}
	for _, family := range families {
		if family.GetName() != metric {
			continue
		}
		for _, m := range family.GetMetric() {
			labels := map[string]string{}
			for _, label := range m.GetLabel() {
				labels[label.GetName()] = label.GetValue()
			}
			result = append(result, series{labels: labels, value: m.GetGauge().GetValue()})
		}
	}
	return result
}

func TestPolicyCollectorExportsNothingWithoutPolicies(t *testing.T) {
	assert.Empty(t, collectSeries(t, generationMetric))
}

func TestPolicyCollectorExportsGeneration(t *testing.T) {
	policy := emptyPolicy()
	policy.Generation = 3

	assert.Equal(t, []series{{
		labels: map[string]string{"policy": "default"},
		value:  3,
	}}, collectSeries(t, generationMetric, policy))
}

func TestPolicyCollectorExportsManageHPATrueAsOne(t *testing.T) {
	policy := emptyPolicy()
	policy.Spec.ManageHPA = true

	assert.Equal(t, []series{{
		labels: map[string]string{"policy": "default"},
		value:  1,
	}}, collectSeries(t, manageHPAMetric, policy))
}

func TestPolicyCollectorExportsManageHPAFalseAsZero(t *testing.T) {
	policy := emptyPolicy()
	policy.Spec.ManageHPA = false

	assert.Equal(t, []series{{
		labels: map[string]string{"policy": "default"},
		value:  0,
	}}, collectSeries(t, manageHPAMetric, policy))
}

func TestPolicyCollectorExportsHeuristicParameter(t *testing.T) {
	policy := emptyPolicy()
	policy.Spec.Resources.CPU.ScalingHeuristic = vhape_types.ResourceHeuristics{
		"percentile-hysteresis": raw(`{"percentile":0.93}`),
	}

	assert.Equal(t, []series{{
		labels: map[string]string{
			"policy":    "default",
			"resource":  "cpu",
			"heuristic": "percentile-hysteresis",
			"parameter": "percentile",
			"value":     "0.93",
		},
		value: 1,
	}}, collectSeries(t, heuristicParameterMetric, policy))
}

func TestPolicyCollectorExportsHeuristicOfMemory(t *testing.T) {
	policy := emptyPolicy()
	policy.Spec.Resources.Memory.ScalingHeuristic = vhape_types.ResourceHeuristics{
		"percentile-hysteresis": raw(`{"percentile":0.93}`),
	}

	exported := collectSeries(t, heuristicParameterMetric, policy)

	require.Len(t, exported, 1)
	assert.Equal(t, "memory", exported[0].labels["resource"])
}

func TestPolicyCollectorExportsOneSeriesPerHeuristicParameter(t *testing.T) {
	policy := emptyPolicy()
	policy.Spec.Resources.CPU.ScalingHeuristic = vhape_types.ResourceHeuristics{
		"percentile-hysteresis": raw(`{"percentile":0.93,"slidingWindow":"24h"}`),
	}

	parameters := []string{}
	for _, s := range collectSeries(t, heuristicParameterMetric, policy) {
		parameters = append(parameters, s.labels["parameter"])
	}

	assert.ElementsMatch(t, []string{"percentile", "slidingWindow"}, parameters)
}

func TestPolicyCollectorExportsScalingRuleParameter(t *testing.T) {
	policy := emptyPolicy()
	policy.Spec.Resources.Memory.ScalingRules = []vhape_types.ScalingRule{
		{"request-floor": raw(`{"value":"80%"}`)},
	}

	assert.Equal(t, []series{{
		labels: map[string]string{
			"policy":    "default",
			"resource":  "memory",
			"rule":      "request-floor",
			"index":     "0",
			"parameter": "value",
			"value":     "80%",
		},
		value: 1,
	}}, collectSeries(t, ruleParameterMetric, policy))
}

func TestPolicyCollectorExportsScalingRulePosition(t *testing.T) {
	policy := emptyPolicy()
	policy.Spec.Resources.Memory.ScalingRules = []vhape_types.ScalingRule{
		{"request-floor": raw(`{"value":"80%"}`)},
		{"request-ceiling": raw(`{"value":"150%"}`)},
	}

	indexes := map[string]string{}
	for _, s := range collectSeries(t, ruleParameterMetric, policy) {
		indexes[s.labels["rule"]] = s.labels["index"]
	}

	assert.Equal(t, map[string]string{"request-floor": "0", "request-ceiling": "1"}, indexes)
}

func TestLabelValue(t *testing.T) {
	for name, tc := range map[string]struct {
		json string
		want string
	}{
		"string without quotes":     {`"24h"`, "24h"},
		"number as written":         {`0.93`, "0.93"},
		"boolean as written":        {`true`, "true"},
		"object without whitespace": {`{"a": 1, "b": [1, 2]}`, `{"a":1,"b":[1,2]}`},
	} {
		t.Run(name, func(t *testing.T) {
			assert.Equal(t, tc.want, labelValue(json.RawMessage(tc.json)))
		})
	}
}

func TestPolicyMetricNamesFollowPrometheusConventions(t *testing.T) {
	policy := emptyPolicy()
	policy.Spec.Resources.CPU.ScalingHeuristic = vhape_types.ResourceHeuristics{
		"percentile-hysteresis": raw(`{"percentile":0.93}`),
	}
	policy.Spec.Resources.Memory.ScalingRules = []vhape_types.ScalingRule{
		{"request-floor": raw(`{"value":"80%"}`)},
	}

	indexer := cache.NewIndexer(cache.MetaNamespaceKeyFunc, cache.Indexers{})
	require.NoError(t, indexer.Add(policy))
	reg := prometheus.NewRegistry()
	reg.MustRegister(newPolicyCollector(vhape_listers.NewVhapePolicyLister(indexer)))

	families, err := reg.Gather()
	require.NoError(t, err)

	problems, err := promlint.NewWithMetricFamilies(families).Lint()
	require.NoError(t, err)

	messages := []string{}
	for _, problem := range problems {
		messages = append(messages, problem.Metric+": "+problem.Text)
	}
	assert.Empty(t, messages, strings.Join(messages, "\n"))
}
