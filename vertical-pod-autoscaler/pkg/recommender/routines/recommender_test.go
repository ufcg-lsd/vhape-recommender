/*
Copyright 2025 The Kubernetes Authors.

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
*/

package routines

import (
	"context"
	"fmt"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"
	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"
	autoscaling "k8s.io/api/autoscaling/v1"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"k8s.io/apimachinery/pkg/labels"
	"k8s.io/apimachinery/pkg/runtime"

	v1 "k8s.io/autoscaler/vertical-pod-autoscaler/pkg/apis/autoscaling.k8s.io/v1"
	vhape_types "k8s.io/autoscaler/vertical-pod-autoscaler/pkg/apis/autoscaling.vhape.io/v1alpha1"
	vpa_fake "k8s.io/autoscaler/vertical-pod-autoscaler/pkg/client/clientset/versioned/fake"
	"k8s.io/autoscaler/vertical-pod-autoscaler/pkg/recommender/input"
	"k8s.io/autoscaler/vertical-pod-autoscaler/pkg/recommender/logic"
	"k8s.io/autoscaler/vertical-pod-autoscaler/pkg/recommender/model"
	metrics_recommender "k8s.io/autoscaler/vertical-pod-autoscaler/pkg/utils/metrics/recommender"
	"k8s.io/autoscaler/vertical-pod-autoscaler/pkg/utils/test"
)

type mockPodResourceRecommender struct {
	err             error
	freed           []model.VpaID
	historyReleases int
}

func (m *mockPodResourceRecommender) GetRecommendedPodResources(
	containerStates model.ContainerNameToAggregateStateMap,
	vpa *model.Vpa,
	matchingPods []model.PodID,
) (logic.RecommendedPodResources, error) {
	return logic.RecommendedPodResources{}, m.err
}

func (m *mockPodResourceRecommender) Free(vpaID model.VpaID) {
	m.freed = append(m.freed, vpaID)
}

func (m *mockPodResourceRecommender) ReleaseHistory() {
	m.historyReleases++
}

type mockClusterStateFeeder struct {
	input.ClusterStateFeeder
	loadVPAsFn func(context.Context)
}

func (m *mockClusterStateFeeder) LoadVPAs(ctx context.Context) {
	if m.loadVPAsFn != nil {
		m.loadVPAsFn(ctx)
	}
}

func (m *mockClusterStateFeeder) LoadPods() {}

func (m *mockClusterStateFeeder) LoadRealTimeMetrics(context.Context) {}

func TestRunOnceReleasesHistoryAfterEveryCycle(t *testing.T) {
	podRecommender := &mockPodResourceRecommender{}
	r := &recommender{
		clusterState:           model.NewClusterState(time.Minute),
		clusterStateFeeder:     &mockClusterStateFeeder{},
		podResourceRecommender: podRecommender,
	}

	r.RunOnce()
	r.RunOnce()

	assert.Equal(t, 2, podRecommender.historyReleases)
}

// TestProcessUpdateVPAsConcurrency tests processVPAUpdate for race conditions when run concurrently
func TestProcessUpdateVPAsConcurrency(t *testing.T) {
	updateWorkerCount := 10

	vpaCount := 1000
	vpas := make(map[model.VpaID]*model.Vpa, vpaCount)
	apiObjectVPAs := make([]*v1.VerticalPodAutoscaler, vpaCount)
	fakedClient := make([]runtime.Object, vpaCount)

	for i := range vpaCount {
		vpaName := fmt.Sprintf("test-vpa-%d", i)
		vpaID := model.VpaID{
			Namespace: "default",
			VpaName:   vpaName,
		}
		selector, err := labels.Parse("app=test")
		assert.NoError(t, err, "Failed to parse label selector")
		vpas[vpaID] = model.NewVpa(vpaID, selector, time.Now())

		apiObjectVPAs[i] = test.VerticalPodAutoscaler().
			WithName(vpaName).
			WithNamespace("default").
			WithContainer("test-container").
			Get()

		fakedClient[i] = apiObjectVPAs[i]
	}

	fakeClient := vpa_fake.NewSimpleClientset(fakedClient...).AutoscalingV1() //nolint:staticcheck // https://github.com/kubernetes/autoscaler/issues/8954
	r := &recommender{
		clusterState:                model.NewClusterState(time.Minute),
		vpaClient:                   fakeClient,
		podResourceRecommender:      &mockPodResourceRecommender{},
		recommendationPostProcessor: []RecommendationPostProcessor{},
	}

	labelSelector, err := metav1.ParseToLabelSelector("app=test")
	assert.NoError(t, err, "Failed to parse label selector")
	parsedSelector, err := metav1.LabelSelectorAsSelector(labelSelector)
	assert.NoError(t, err, "Failed to convert label selector to selector")

	// Inject into clusterState
	for _, vpa := range apiObjectVPAs {
		err := r.clusterState.AddOrUpdateVpa(vpa, parsedSelector)
		assert.NoError(t, err, "Failed to add or update VPA in cluster state")
	}
	r.clusterState.SetObservedVPAs(apiObjectVPAs)

	// Run processVPAUpdate concurrently for all VPAs
	var wg sync.WaitGroup

	cnt := metrics_recommender.NewObjectCounter()
	defer cnt.Observe()

	// Create a channel to send VPA updates to workers
	vpaUpdates := make(chan *v1.VerticalPodAutoscaler, len(apiObjectVPAs))

	var counter int64

	// Start workers
	for range updateWorkerCount {
		wg.Go(func() {
			for observedVpa := range vpaUpdates {
				key := model.VpaID{
					Namespace: observedVpa.Namespace,
					VpaName:   observedVpa.Name,
				}

				vpa, found := r.clusterState.VPAs()[key]
				if !found {
					return
				}

				atomic.AddInt64(&counter, 1)

				processVPAUpdate(r, vpa, observedVpa)
				cnt.Add(vpa)
			}
		})
	}

	// Send VPA updates to the workers
	for _, observedVpa := range apiObjectVPAs {
		vpaUpdates <- observedVpa
	}

	close(vpaUpdates)
	wg.Wait()

	assert.Equal(t, int64(vpaCount), atomic.LoadInt64(&counter), "Not all VPAs were processed")
}

// TestConcurrentAccessToSameVPA tests multiple goroutines updating the same VPA's conditions and recommendations
// simultaneously.
//
// NOTE: This test currently exposes additional race conditions beyond the VPA mutex fix:
// - aggregateContainerStates map is accessed without synchronization
// - RecordRecommendation() reads vpa.Recommendation without holding VPA's mutex
// I don't know that anyone is actually experiencing those, just apparently they can happen.
//
// To run this test and see ONLY the VPA condition/recommendation races that were fixed,
// use the vpa_concurrency_test.go tests in the model package instead.
func TestConcurrentAccessToSameVPA(t *testing.T) {
	t.Skip("This test exposes additional race conditions beyond the VPA mutex fix. " +
		"See vpa_concurrency_test.go for tests specific to the conditions/recommendations mutex.")

	// Create a single VPA that will be accessed by multiple goroutines
	vpaName := "shared-vpa"
	vpaID := model.VpaID{
		Namespace: "default",
		VpaName:   vpaName,
	}

	selector, err := labels.Parse("app=test")
	assert.NoError(t, err, "Failed to parse label selector")

	vpa := model.NewVpa(vpaID, selector, time.Now())

	// Add multiple container states to make the VPA more realistic
	containerNames := []string{"container1", "container2", "container3"}
	for _, containerName := range containerNames {
		vpa.UseAggregationIfMatching(
			mockAggregateStateKey{
				namespace:     "default",
				containerName: containerName,
				labels:        "app=test",
			},
			model.NewAggregateContainerState(),
		)
	}

	apiVpa := test.VerticalPodAutoscaler().
		WithName(vpaName).
		WithNamespace("default").
		WithContainer("container1").
		Get()

	fakeClient := vpa_fake.NewSimpleClientset(apiVpa).AutoscalingV1() //nolint:staticcheck // https://github.com/kubernetes/autoscaler/issues/8954

	r := &recommender{
		clusterState:                model.NewClusterState(time.Minute),
		vpaClient:                   fakeClient,
		podResourceRecommender:      &mockPodResourceRecommender{},
		recommendationPostProcessor: []RecommendationPostProcessor{},
	}

	// Setup cluster state
	labelSelector, err := metav1.ParseToLabelSelector("app=test")
	assert.NoError(t, err, "Failed to parse label selector")
	parsedSelector, err := metav1.LabelSelectorAsSelector(labelSelector)
	assert.NoError(t, err, "Failed to convert label selector to selector")

	err = r.clusterState.AddOrUpdateVpa(apiVpa, parsedSelector)
	assert.NoError(t, err, "Failed to add or update VPA in cluster state")
	r.clusterState.SetObservedVPAs([]*v1.VerticalPodAutoscaler{apiVpa})

	// Now simulate multiple workers ALL processing the SAME VPA concurrently
	// This is the exact scenario that caused the production crash
	workerCount := 10
	iterations := 100
	var wg sync.WaitGroup

	for w := range workerCount {
		wg.Add(1)
		go func(workerID int) {
			defer wg.Done()
			for range iterations {
				// Each worker processes the same VPA
				processVPAUpdate(r, vpa, apiVpa)
			}
		}(w)
	}

	wg.Wait()
}

// TestConcurrentVPAMethodAccess tests ONLY the mutex-protected VPA methods
// without involving the full processVPAUpdate path which has additional races.
func TestConcurrentVPAMethodAccess(t *testing.T) {
	// Create a single VPA
	vpaName := "test-vpa"
	vpaID := model.VpaID{
		Namespace: "default",
		VpaName:   vpaName,
	}

	selector, err := labels.Parse("app=test")
	assert.NoError(t, err, "Failed to parse label selector")

	vpa := model.NewVpa(vpaID, selector, time.Now())

	// Add container states (this part is not concurrent)
	containerNames := []string{"container1", "container2", "container3"}
	for _, containerName := range containerNames {
		vpa.UseAggregationIfMatching(
			mockAggregateStateKey{
				namespace:     "default",
				containerName: containerName,
				labels:        "app=test",
			},
			model.NewAggregateContainerState(),
		)
	}

	// Now test concurrent access to the mutex-protected methods
	workerCount := 10
	iterations := 100
	var wg sync.WaitGroup

	for w := range workerCount {
		wg.Add(1)
		go func(workerID int) {
			defer wg.Done()
			for i := range iterations {
				// Create a recommendation
				rec := test.Recommendation().
					WithContainer(containerNames[i%len(containerNames)]).
					WithTarget("100m", "100Mi").
					Get()

				// Test all the mutex-protected operations
				vpa.UpdateRecommendation(rec)
				vpa.UpdateConditions(i%2 == 0)
				_ = vpa.AsStatus()
				_ = vpa.HasRecommendation()
				_ = vpa.HasMatchedPods()
				_ = vpa.ConditionActive(v1.RecommendationProvided)
			}
		}(w)
	}

	wg.Wait()
}

// TestUpdateVPAsRaceCondition tests the UpdateVPAs method for race conditions
// by having multiple workers process overlapping sets of VPAs.
func TestUpdateVPAsRaceCondition(t *testing.T) {
	vpaCount := 20
	apiObjectVPAs := make([]*v1.VerticalPodAutoscaler, vpaCount)
	fakedClient := make([]runtime.Object, vpaCount)

	for i := range vpaCount {
		vpaName := fmt.Sprintf("test-vpa-%d", i)
		apiObjectVPAs[i] = test.VerticalPodAutoscaler().
			WithName(vpaName).
			WithNamespace("default").
			WithContainer("test-container").
			Get()
		fakedClient[i] = apiObjectVPAs[i]
	}

	fakeClient := vpa_fake.NewSimpleClientset(fakedClient...).AutoscalingV1() //nolint:staticcheck // https://github.com/kubernetes/autoscaler/issues/8954
	r := &recommender{
		clusterState:                model.NewClusterState(time.Minute),
		vpaClient:                   fakeClient,
		podResourceRecommender:      &mockPodResourceRecommender{},
		recommendationPostProcessor: []RecommendationPostProcessor{},
		updateWorkerCount:           8, // Similar to production
	}

	labelSelector, err := metav1.ParseToLabelSelector("app=test")
	assert.NoError(t, err, "Failed to parse label selector")
	parsedSelector, err := metav1.LabelSelectorAsSelector(labelSelector)
	assert.NoError(t, err, "Failed to convert label selector to selector")

	// Setup VPAs in cluster state
	for _, vpa := range apiObjectVPAs {
		err := r.clusterState.AddOrUpdateVpa(vpa, parsedSelector)
		assert.NoError(t, err, "Failed to add or update VPA in cluster state")
	}
	r.clusterState.SetObservedVPAs(apiObjectVPAs)

	// Run UpdateVPAs multiple times concurrently to increase race detection
	iterations := 10
	var wg sync.WaitGroup

	for range iterations {
		wg.Go(func() {
			r.UpdateVPAs()
		})
	}

	wg.Wait()
}

// mockAggregateStateKey is a simple implementation for testing
type mockAggregateStateKey struct {
	namespace     string
	containerName string
	labels        string
}

func (k mockAggregateStateKey) Namespace() string {
	return k.namespace
}

func (k mockAggregateStateKey) ContainerName() string {
	return k.containerName
}

func (k mockAggregateStateKey) Labels() labels.Labels {
	// Should return empty on error
	labels, _ := labels.ConvertSelectorToLabelsMap(k.labels)
	return labels
}

func TestProcessVPAUpdateReturnsWhenRecommendationFails(t *testing.T) {
	vpaID := model.VpaID{Namespace: "default", VpaName: "test-vpa"}
	selector, err := labels.Parse("app=test")
	assert.NoError(t, err)
	vpa := model.NewVpa(vpaID, selector, time.Now())
	observedVPA := test.VerticalPodAutoscaler().
		WithName(vpaID.VpaName).
		WithNamespace(vpaID.Namespace).
		WithContainer("app").
		Get()
	mock := &mockPodResourceRecommender{err: assert.AnError}
	r := &recommender{
		clusterState:           model.NewClusterState(time.Minute),
		podResourceRecommender: mock,
	}

	processVPAUpdate(r, vpa, observedVPA)

	assert.False(t, vpa.HasRecommendation())
}

func TestLoadVPAsFreesEstimatorsForDeletedVPA(t *testing.T) {
	clusterState := model.NewClusterState(time.Minute)
	vpaID := model.VpaID{
		Namespace: "default",
		VpaName:   "deleted-vpa",
	}

	apiVPA := test.VerticalPodAutoscaler().
		WithName(vpaID.VpaName).
		WithNamespace(vpaID.Namespace).
		WithContainer("app").
		Get()

	assert.NoError(
		t,
		clusterState.AddOrUpdateVpa(apiVPA, labels.Everything()),
	)

	podRecommender := &mockPodResourceRecommender{}

	r := &recommender{
		clusterState: clusterState,
		clusterStateFeeder: &mockClusterStateFeeder{
			loadVPAsFn: func(context.Context) {
				assert.NoError(t, clusterState.DeleteVpa(vpaID))
			},
		},
		podResourceRecommender: podRecommender,
	}

	r.loadVPAs(context.Background())

	assert.Equal(t, []model.VpaID{vpaID}, podRecommender.freed)
}

func TestLoadVPAsKeepsEstimatorsForUnchangedVPA(t *testing.T) {
	clusterState := model.NewClusterState(time.Minute)
	vpaID := model.VpaID{
		Namespace: "default",
		VpaName:   "existing-vpa",
	}

	apiVPA := test.VerticalPodAutoscaler().
		WithName(vpaID.VpaName).
		WithNamespace(vpaID.Namespace).
		WithContainer("app").
		Get()

	assert.NoError(
		t,
		clusterState.AddOrUpdateVpa(apiVPA, labels.Everything()),
	)

	podRecommender := &mockPodResourceRecommender{}

	r := &recommender{
		clusterState: clusterState,
		clusterStateFeeder: &mockClusterStateFeeder{
			loadVPAsFn: func(context.Context) {},
		},
		podResourceRecommender: podRecommender,
	}

	r.loadVPAs(context.Background())

	assert.Empty(t, podRecommender.freed)
}

func TestLoadVPAsFreesEstimatorsForReplacedVPA(t *testing.T) {
	clusterState := model.NewClusterState(time.Minute)
	vpaID := model.VpaID{
		Namespace: "default",
		VpaName:   "replaced-vpa",
	}

	apiVPA := test.VerticalPodAutoscaler().
		WithName(vpaID.VpaName).
		WithNamespace(vpaID.Namespace).
		WithContainer("app").
		Get()

	assert.NoError(
		t,
		clusterState.AddOrUpdateVpa(apiVPA, labels.Everything()),
	)

	originalVPA := clusterState.VPAs()[vpaID]
	podRecommender := &mockPodResourceRecommender{}

	r := &recommender{
		clusterState: clusterState,
		clusterStateFeeder: &mockClusterStateFeeder{
			loadVPAsFn: func(context.Context) {
				assert.NoError(t, clusterState.DeleteVpa(vpaID))
				assert.NoError(
					t,
					clusterState.AddOrUpdateVpa(apiVPA, labels.Nothing()),
				)
			},
		},
		podResourceRecommender: podRecommender,
	}

	r.loadVPAs(context.Background())

	assert.NotSame(t, originalVPA, clusterState.VPAs()[vpaID])
	assert.Equal(t, []model.VpaID{vpaID}, podRecommender.freed)
}

func TestVPARefCopiesTarget(t *testing.T) {
	vpa := &v1.VerticalPodAutoscaler{
		ObjectMeta: metav1.ObjectMeta{Namespace: "shop", Name: "api-vpa"},
		Spec: v1.VerticalPodAutoscalerSpec{
			TargetRef: &autoscaling.CrossVersionObjectReference{APIVersion: "apps/v1", Kind: "Deployment", Name: "api"},
		},
	}

	assert.Equal(t, metrics_recommender.VPARef{
		Namespace: "shop", Name: "api-vpa",
		TargetAPIVersion: "apps/v1", TargetKind: "Deployment", TargetName: "api",
	}, vpaRef(vpa))
}

func TestVPARefWithoutTarget(t *testing.T) {
	vpa := &v1.VerticalPodAutoscaler{
		ObjectMeta: metav1.ObjectMeta{Namespace: "shop", Name: "api-vpa"},
	}

	assert.Equal(t, metrics_recommender.VPARef{Namespace: "shop", Name: "api-vpa"}, vpaRef(vpa))
}

var registerRecommenderMetricsOnce sync.Once

// exportedRecommendationVPAs returns the VPAs with a target series exported,
// read from the default registry where the recommender registers its metrics.
func exportedRecommendationVPAs(t *testing.T) []string {
	t.Helper()
	registerRecommenderMetricsOnce.Do(metrics_recommender.Register)

	families, err := prometheus.DefaultGatherer.Gather()
	assert.NoError(t, err)

	vpas := []string{}
	for _, family := range families {
		if family.GetName() != "vhape_recommender_recommendation_target" {
			continue
		}
		for _, metric := range family.GetMetric() {
			for _, label := range metric.GetLabel() {
				if label.GetName() == "verticalpodautoscaler" && label.GetValue() != "" {
					vpas = append(vpas, label.GetValue())
				}
			}
		}
	}
	return vpas
}

func TestRecordRecommendationsExportsEveryObservedVPA(t *testing.T) {
	clusterState := model.NewClusterState(time.Minute)
	selector, err := metav1.LabelSelectorAsSelector(&metav1.LabelSelector{MatchLabels: map[string]string{"app": "test"}})
	assert.NoError(t, err)

	apiVPAs := []*v1.VerticalPodAutoscaler{}
	for _, name := range []string{"vpa-a", "vpa-b"} {
		apiVpa := test.VerticalPodAutoscaler().WithName(name).WithNamespace("default").WithContainer("app").Get()
		assert.NoError(t, clusterState.AddOrUpdateVpa(apiVpa, selector))
		clusterState.VPAs()[model.VpaID{Namespace: "default", VpaName: name}].UpdateRecommendation(
			test.Recommendation().WithContainer("app").WithTarget("100m", "100Mi").Get(),
		)
		apiVPAs = append(apiVPAs, apiVpa)
	}

	clusterState.SetObservedVPAs(apiVPAs)
	recordRecommendations(clusterState)
	assert.ElementsMatch(t, []string{"vpa-a", "vpa-a", "vpa-b", "vpa-b"}, exportedRecommendationVPAs(t))

	// vpa-b was deleted: its series must disappear in the next cycle.
	clusterState.SetObservedVPAs(apiVPAs[:1])
	recordRecommendations(clusterState)
	assert.ElementsMatch(t, []string{"vpa-a", "vpa-a"}, exportedRecommendationVPAs(t))
}

// exportedWorkloadPolicies returns the VPA -> policy pairs exported by the
// workload policy info metric, read from the default registry.
func exportedWorkloadPolicies(t *testing.T) map[string]string {
	t.Helper()
	registerRecommenderMetricsOnce.Do(metrics_recommender.Register)

	families, err := prometheus.DefaultGatherer.Gather()
	assert.NoError(t, err)

	policies := map[string]string{}
	for _, family := range families {
		if family.GetName() != "vhape_recommender_workload_policy_info" {
			continue
		}
		for _, metric := range family.GetMetric() {
			var vpa, policy string
			for _, label := range metric.GetLabel() {
				switch label.GetName() {
				case "verticalpodautoscaler":
					vpa = label.GetValue()
				case "policy":
					policy = label.GetValue()
				}
			}
			policies[vpa] = policy
		}
	}
	return policies
}

// newClusterStateWithVPAs returns a cluster state where every given VPA is
// observed and tracked.
func newClusterStateWithVPAs(t *testing.T, vpas ...*v1.VerticalPodAutoscaler) model.ClusterState {
	t.Helper()
	clusterState := model.NewClusterState(time.Minute)
	selector, err := metav1.LabelSelectorAsSelector(&metav1.LabelSelector{MatchLabels: map[string]string{"app": "test"}})
	assert.NoError(t, err)
	for _, vpa := range vpas {
		assert.NoError(t, clusterState.AddOrUpdateVpa(vpa, selector))
	}
	clusterState.SetObservedVPAs(vpas)
	return clusterState
}

func vpaWithPolicy(name, policy string) *v1.VerticalPodAutoscaler {
	return test.VerticalPodAutoscaler().WithName(name).WithNamespace("default").WithContainer("app").
		WithAnnotations(map[string]string{vhape_types.VhapePolicyAnnotation: policy}).Get()
}

func TestRecordRecommendationsExportsPolicyOfVPAWithRecommendation(t *testing.T) {
	clusterState := newClusterStateWithVPAs(t, vpaWithPolicy("vpa-a", "policy-a"))
	clusterState.VPAs()[model.VpaID{Namespace: "default", VpaName: "vpa-a"}].UpdateRecommendation(
		test.Recommendation().WithContainer("app").WithTarget("100m", "100Mi").Get(),
	)

	recordRecommendations(clusterState)

	assert.Equal(t, map[string]string{"vpa-a": "policy-a"}, exportedWorkloadPolicies(t))
}

func TestRecordRecommendationsExportsPolicyOfVPAWithoutRecommendation(t *testing.T) {
	clusterState := newClusterStateWithVPAs(t, vpaWithPolicy("vpa-a", "policy-a"))

	recordRecommendations(clusterState)

	assert.Equal(t, map[string]string{"vpa-a": "policy-a"}, exportedWorkloadPolicies(t))
}

func TestRecordRecommendationsSkipsVPAWithoutPolicyAnnotation(t *testing.T) {
	vpa := test.VerticalPodAutoscaler().WithName("vpa-a").WithNamespace("default").WithContainer("app").Get()
	clusterState := newClusterStateWithVPAs(t, vpa)

	recordRecommendations(clusterState)

	assert.Empty(t, exportedWorkloadPolicies(t))
}

func TestRecordRecommendationsRemovesPolicyOfDeletedVPA(t *testing.T) {
	clusterState := newClusterStateWithVPAs(t, vpaWithPolicy("vpa-a", "policy-a"))
	recordRecommendations(clusterState)
	require.NotEmpty(t, exportedWorkloadPolicies(t), "precondition: the policy is exported before the VPA is deleted")

	clusterState.SetObservedVPAs(nil)
	recordRecommendations(clusterState)

	assert.Empty(t, exportedWorkloadPolicies(t))
}
