package recommender

// This file exports the spec of every VhapePolicy as Prometheus gauges:
//
//	vhape_recommender_policy_generation{policy}
//	vhape_recommender_policy_manage_hpa{policy}
//	vhape_recommender_policy_heuristic_parameter_info{policy, resource, heuristic, parameter, value}
//	vhape_recommender_policy_scaling_rule_parameter_info{policy, resource, rule, index, parameter, value}
//
// Unlike the recommendation metrics, these gauges do not keep any state. They
// are produced by a custom collector that reads the VhapePolicy informer cache
// on each scrape. This is why it implements prometheus.Collector itself instead
// of using GaugeVecs.
//
// Heuristic and scaling rule parameters are kept raw in the CRD, because each
// heuristic and rule owns its own schema. They are exported as written in the
// spec, in the value label, so that new heuristics and rules show up here
// without changes. See rawParameters.

import (
	"bytes"
	"encoding/json"
	"strconv"

	"github.com/prometheus/client_golang/prometheus"
	"k8s.io/apimachinery/pkg/labels"
	"k8s.io/apimachinery/pkg/runtime"
	"k8s.io/klog/v2"

	vhape_types "k8s.io/autoscaler/vertical-pod-autoscaler/pkg/apis/autoscaling.vhape.io/v1alpha1"
	vhape_listers "k8s.io/autoscaler/vertical-pod-autoscaler/pkg/client/listers/autoscaling.vhape.io/v1alpha1"
)

var (
	policyGenerationDesc = prometheus.NewDesc(
		vhapeMetricsNamespace+"_policy_generation",
		"metadata.generation of the VhapePolicy.",
		[]string{"policy"}, nil,
	)
	policyManageHPADesc = prometheus.NewDesc(
		vhapeMetricsNamespace+"_policy_manage_hpa",
		"spec.manageHpa of the VhapePolicy: 1 when true, 0 when false.",
		[]string{"policy"}, nil,
	)
	policyHeuristicParameterDesc = prometheus.NewDesc(
		vhapeMetricsNamespace+"_policy_heuristic_parameter_info",
		"Parameter of the scaling heuristic of a VhapePolicy resource, with its value as written in the spec. Always 1.",
		[]string{"policy", "resource", "heuristic", "parameter", "value"}, nil,
	)
	policyScalingRuleParameterDesc = prometheus.NewDesc(
		vhapeMetricsNamespace+"_policy_scaling_rule_parameter_info",
		"Parameter of a scaling rule of a VhapePolicy resource, with its value as written in the spec. index is the position of the rule in scalingRules. Always 1.",
		[]string{"policy", "resource", "rule", "index", "parameter", "value"}, nil,
	)
)

type policyCollector struct {
	lister vhape_listers.VhapePolicyLister
}

func RegisterPolicyCollector(lister vhape_listers.VhapePolicyLister) {
	prometheus.MustRegister(newPolicyCollector(lister))
}

func newPolicyCollector(lister vhape_listers.VhapePolicyLister) prometheus.Collector {
	return &policyCollector{lister: lister}
}

func (c *policyCollector) Describe(ch chan<- *prometheus.Desc) {
	ch <- policyGenerationDesc
	ch <- policyManageHPADesc
	ch <- policyHeuristicParameterDesc
	ch <- policyScalingRuleParameterDesc
}

// Collect is called on each scrape. It lists the policies from the informer
// cache and sends one constant metric per value.
func (c *policyCollector) Collect(ch chan<- prometheus.Metric) {
	policies, err := c.lister.List(labels.Everything())
	if err != nil {
		klog.ErrorS(err, "Cannot list VhapePolicies for metrics")
		return
	}

	for _, policy := range policies {
		ch <- prometheus.MustNewConstMetric(policyGenerationDesc, prometheus.GaugeValue, float64(policy.Generation), policy.Name)

		manageHPA := 0.0
		if policy.Spec.ManageHPA {
			manageHPA = 1
		}
		ch <- prometheus.MustNewConstMetric(policyManageHPADesc, prometheus.GaugeValue, manageHPA, policy.Name)

		collectResource(ch, policy.Name, "cpu", policy.Spec.Resources.CPU)
		collectResource(ch, policy.Name, "memory", policy.Spec.Resources.Memory)
	}
}

// collectResource sends the heuristic and scaling rules of one resource of a policy.
//
// The CRD allows exactly one heuristic per resource and exactly one rule per
// scalingRules item, so each map has a single key.
func collectResource(ch chan<- prometheus.Metric, policy, resource string, spec vhape_types.ResourceScalingSpec) {
	for heuristic, parameters := range spec.ScalingHeuristic {
		for name, value := range rawParameters(parameters) {
			ch <- prometheus.MustNewConstMetric(policyHeuristicParameterDesc, prometheus.GaugeValue, 1,
				policy, resource, heuristic, name, value)
		}
	}

	for index, item := range spec.ScalingRules {
		for rule, parameters := range item {
			for name, value := range rawParameters(parameters) {
				ch <- prometheus.MustNewConstMetric(policyScalingRuleParameterDesc, prometheus.GaugeValue, 1,
					policy, resource, rule, strconv.Itoa(index), name, value)
			}
		}
	}
}

// rawParameters decodes the raw parameters of a heuristic or scaling rule and
// returns each value as written in the spec.
func rawParameters(raw runtime.RawExtension) map[string]string {
	if len(raw.Raw) == 0 {
		return nil
	}

	var parameters map[string]json.RawMessage
	if err := json.Unmarshal(raw.Raw, &parameters); err != nil {
		klog.V(4).InfoS("Cannot decode VhapePolicy parameters for metrics", "error", err)
		return nil
	}

	values := make(map[string]string, len(parameters))
	for name, value := range parameters {
		values[name] = labelValue(value)
	}
	return values
}

// labelValue returns the text of a JSON value as it should appear in the value label:
//	"24h"    → 24h      (a string, without its quotes)
//	0.93     → 0.93     (any other type, as its JSON text)
//	{"a": 1} → {"a":1}  (without whitespace)
func labelValue(value json.RawMessage) string {
	var text string
	if json.Unmarshal(value, &text) == nil {
		return text
	}

	var compact bytes.Buffer
	if json.Compact(&compact, value) != nil {
		return string(value)
	}
	return compact.String()
}
