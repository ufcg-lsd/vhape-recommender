package logic

import (
	"fmt"
	"slices"
	"sort"
	"sync"

	autoscaling "k8s.io/api/autoscaling/v1"
	"k8s.io/apimachinery/pkg/types"
	vpa_types "k8s.io/autoscaler/vertical-pod-autoscaler/pkg/apis/autoscaling.k8s.io/v1"
	vhape_types "k8s.io/autoscaler/vertical-pod-autoscaler/pkg/apis/autoscaling.vhape.io/v1alpha1"
	vhape_listers "k8s.io/autoscaler/vertical-pod-autoscaler/pkg/client/listers/autoscaling.vhape.io/v1alpha1"
	"k8s.io/autoscaler/vertical-pod-autoscaler/pkg/recommender/initialrequests"
	"k8s.io/autoscaler/vertical-pod-autoscaler/pkg/recommender/input/history"
	input_metrics "k8s.io/autoscaler/vertical-pod-autoscaler/pkg/recommender/input/metrics"
	"k8s.io/autoscaler/vertical-pod-autoscaler/pkg/recommender/logic/estimators"
	"k8s.io/autoscaler/vertical-pod-autoscaler/pkg/recommender/logic/recommendation"
	"k8s.io/autoscaler/vertical-pod-autoscaler/pkg/recommender/logic/scalingrules"
	"k8s.io/autoscaler/vertical-pod-autoscaler/pkg/recommender/model"
	vpa_utils "k8s.io/autoscaler/vertical-pod-autoscaler/pkg/utils/vpa"
	"k8s.io/klog/v2"
)

// PodResourceRecommender computes resource recommendations for a VPA object.
type PodResourceRecommender interface {
	GetRecommendedPodResources(
		containerNameToAggregateStateMap model.ContainerNameToAggregateStateMap,
		vpa *model.Vpa,
		matchingPods []model.PodID,
	) (RecommendedPodResources, error)

	Free(vpaID model.VpaID)

	// ReleaseHistory drops the usage history held for the recommendation cycle
	// that just ended. It is called after every cycle. The first one drops the
	// usage read at startup, since that cycle creates and seeds the estimators of
	// every VPA, and every one drops the namespace histories read in the cycle.
	ReleaseHistory()
}

// PodRecommendationLimits contains global pod minimum recommendation limits.
//
// The values are defined at pod level and are divided by the number of
// containers when calculating per-container constraints. Follows the original VPA logic.
type PodRecommendationLimits struct {
	PodMinCPUMillicores float64
	PodMinMemoryMb      float64
}

// RecommendationFormat controls how numeric values are rendered in outputs.
type RecommendationFormat struct {
	HumanizeMemory     bool
	RoundCPUMillicores int
	RoundMemoryBytes   int
}

// RecommendedPodResources maps container names to their resource recommendations.
type RecommendedPodResources map[string]recommendation.ResourceRecommendation

// ResourceEstimators contains the recommendation pipeline for each supported
// resource.
type ResourceEstimators struct {
	CPU       resourceEstimator
	Memory    resourceEstimator
	policyUID types.UID
	// policyGeneration is the generation of the policy spec the estimators
	// were built from, so that an edit to the spec recreates them.
	policyGeneration int64
}

// resourceEstimator groups a resource's heuristic with the scaling rules that
// must be applied to its recommendation.
type resourceEstimator struct {
	estimator    estimators.ResourceEstimator
	scalingRules []scalingrules.ScalingRule
}

// podResourceRecommender is the default PodResourceRecommender implementation.
//
// It fetches VhapePolicy objects, collects current usage metrics, feeds
// resource estimators, and converts estimator outputs into VPA-compatible
// recommendations.
type podResourceRecommender struct {
	config        PodRecommendationLimits
	policyLister  vhape_listers.VhapePolicyLister
	metricsClient input_metrics.MetricsClient
	mu            sync.Mutex

	// estimators caches resource estimators by VPA.
	// Estimators keep usage history in memory, so they must be reused across
	// recommendation cycles for the same VPA.
	estimators map[model.VpaID]*ResourceEstimators

	// startupHistory holds the usage read from Prometheus at startup, when the
	// recommender runs with --storage=prometheus. It seeds estimators when they
	// are created and is released after the first recommendation cycle.
	//
	// Estimators created after that, for a new VPA or for a VPA that moved to
	// another policy, read the history of their workload from historyProvider.
	historyMu       sync.RWMutex
	startupHistory  map[model.PodID]*history.PodHistory
	historyReleased bool
	historyProvider history.NamespaceHistoryProvider

	// namespaceHistories holds the history of each namespace read in the
	// current cycle, so that VPAs of the same namespace created in the same
	// cycle read it only once. It is dropped by ReleaseHistory.
	namespaceHistories map[string]*namespaceHistory
}

// namespaceHistory is the history of a namespace, read at most once per cycle.
type namespaceHistory struct {
	once         sync.Once
	podHistories map[model.PodID]*history.PodHistory
}

// CreatePodResourceRecommender returns the primary recommender.
// startupHistory and historyProvider may be nil, in which case estimators
// start without history.
func CreatePodResourceRecommender(
	config PodRecommendationLimits,
	policyLister vhape_listers.VhapePolicyLister,
	metricsClient input_metrics.MetricsClient,
	startupHistory map[model.PodID]*history.PodHistory,
	historyProvider history.NamespaceHistoryProvider,
) PodResourceRecommender {
	return &podResourceRecommender{
		config:          config,
		policyLister:    policyLister,
		metricsClient:   metricsClient,
		estimators:      make(map[model.VpaID]*ResourceEstimators),
		startupHistory:  startupHistory,
		historyProvider: historyProvider,
	}
}

// GetRecommendedPodResources returns recommendations for all containers managed by a VPA.
func (r *podResourceRecommender) GetRecommendedPodResources(
	containerStates model.ContainerNameToAggregateStateMap,
	vpa *model.Vpa,
	matchingPods []model.PodID,
) (RecommendedPodResources, error) {
	if vpa == nil {
		return nil, fmt.Errorf("VPA is nil")
	}

	policy, err := r.fetchPolicy(vpa)
	if err != nil {
		return nil, err
	}

	resourceEstimators, created, err := r.getOrCreateEstimators(vpa, policy)
	if err != nil {
		return nil, err
	}

	recommendations := make(RecommendedPodResources)
	if len(containerStates) == 0 {
		return recommendations, nil
	}

	if created {
		r.loadHistory(vpa, matchingPods, containerStates, resourceEstimators)
	}

	usage, err := r.collectCurrentUsage(matchingPods)
	if err != nil {
		return nil, fmt.Errorf("VPA %q/%q: collect current usage: %w", vpa.ID.Namespace, vpa.ID.VpaName, err)
	}

	for containerName := range containerStates {
		if cpuSamples := usage.CPU[containerName]; len(cpuSamples) > 0 {
			resourceEstimators.CPU.estimator.FeedSamples(containerName, cpuSamples)
		}
		if memorySamples := usage.Memory[containerName]; len(memorySamples) > 0 {
			resourceEstimators.Memory.estimator.FeedSamples(containerName, memorySamples)
		}
	}

	for containerName, state := range containerStates {
		recommendation, err := r.recommendContainerResources(
			containerName,
			state,
			vpa,
			resourceEstimators,
			len(containerStates),
		)
		if err != nil {
			return nil, fmt.Errorf("VPA %q/%q: recommend resources for container %q: %w", vpa.ID.Namespace, vpa.ID.VpaName, containerName, err)
		}
		recommendations[containerName] = recommendation
	}

	return recommendations, nil
}

// loadHistory seeds newly created estimators with usage history, so they do
// not wait for a full coverage window again after a restart, a policy change
// or the creation of a VPA for a workload that was already running.
//
// The history comes from the usage read at startup while it is held, and from
// a query for the workload of the VPA afterwards.
//
// A pod belongs to the VPA when it is one of its live pods or when its last
// known labels match the VPA selector. The labels cover pods that no longer
// exist, such as replicas replaced by a rollout. The live pods cover pods
// whose labels Prometheus does not know, which is common, since the pod labels
// metric usually exists only for pods that Prometheus scrapes.
func (r *podResourceRecommender) loadHistory(
	vpa *model.Vpa,
	matchingPods []model.PodID,
	containerStates model.ContainerNameToAggregateStateMap,
	est *ResourceEstimators,
) {
	// The startup history is never written to, so it is safe to read it after
	// the lock is released.
	r.historyMu.RLock()
	podHistories, released := r.startupHistory, r.historyReleased
	r.historyMu.RUnlock()

	if released {
		podHistories = r.fetchWorkloadHistory(vpa)
	}
	if len(podHistories) == 0 {
		return
	}

	livePods := make(map[model.PodID]struct{}, len(matchingPods))
	for _, podID := range matchingPods {
		livePods[podID] = struct{}{}
	}

	cpuSamples := make(map[string][]estimators.TimedSample)
	memorySamples := make(map[string][]estimators.TimedSample)
	pods := 0
	for podID, podHistory := range podHistories {
		// Pods that no longer run are matched by their last known labels or by
		// the controllers that owned them.
		_, isLive := livePods[podID]
		matchesLabels := vpa.PodSelector != nil &&
			vpa_utils.PodLabelsMatchVPA(podID.Namespace, podHistory.LastLabels, vpa.ID.Namespace, vpa.PodSelector)
		matchesOwner := podID.Namespace == vpa.ID.Namespace && isOwnedBy(podHistory.Owners, vpa.TargetRef)
		if !isLive && !matchesLabels && !matchesOwner {
			continue
		}

		pods++
		for containerName, samples := range podHistory.Samples {
			if _, found := containerStates[containerName]; !found {
				continue
			}
			for _, sample := range samples {
				timed := estimators.TimedSample{Value: sample.Usage, Timestamp: sample.MeasureStart}
				switch sample.Resource {
				case model.ResourceCPU:
					cpuSamples[containerName] = append(cpuSamples[containerName], timed)
				case model.ResourceMemory:
					memorySamples[containerName] = append(memorySamples[containerName], timed)
				}
			}
		}
	}

	for containerName, samples := range cpuSamples {
		est.CPU.estimator.LoadHistory(containerName, samples)
	}
	for containerName, samples := range memorySamples {
		est.Memory.estimator.LoadHistory(containerName, samples)
	}

	klog.V(3).InfoS(
		"Estimators seeded from usage history",
		"vpa", klog.KRef(vpa.ID.Namespace, vpa.ID.VpaName),
		"pods", pods,
	)
}

// fetchWorkloadHistory reads the usage history of the namespace of a VPA. The
// pods that belong to the VPA are picked by loadHistory, by their owners.
//
// Each namespace is read at most once per cycle, and VPAs of the same namespace
// share the result, even when it failed. It returns nil when there is no
// history provider or the history cannot be read, in which case the estimators
// start without history.
func (r *podResourceRecommender) fetchWorkloadHistory(vpa *model.Vpa) map[model.PodID]*history.PodHistory {
	if r.historyProvider == nil {
		return nil
	}

	r.historyMu.Lock()
	if r.namespaceHistories == nil {
		r.namespaceHistories = make(map[string]*namespaceHistory)
	}
	entry, found := r.namespaceHistories[vpa.ID.Namespace]
	if !found {
		entry = &namespaceHistory{}
		r.namespaceHistories[vpa.ID.Namespace] = entry
	}
	r.historyMu.Unlock()

	entry.once.Do(func() {
		podHistories, err := r.historyProvider.GetNamespaceHistory(vpa.ID.Namespace)
		if err != nil {
			klog.ErrorS(err,
				"Cannot read usage history; estimators start without it",
				"namespace", vpa.ID.Namespace,
			)
			return
		}
		entry.podHistories = podHistories
	})
	return entry.podHistories
}

// isOwnedBy reports whether the VPA target is one of the controllers that own a pod.
func isOwnedBy(owners []history.PodOwner, targetRef *autoscaling.CrossVersionObjectReference) bool {
	if targetRef == nil {
		return false
	}
	return slices.ContainsFunc(owners, func(owner history.PodOwner) bool {
		return owner.Kind == targetRef.Kind && owner.Name == targetRef.Name
	})
}

// getOrCreateEstimators returns the estimators associated with a VPA, and
// whether they were just created.
// The estimators are recreated when the VPA annotation points to another
// policy, or when the spec of its policy is edited.
//
// The heuristics configured in the policy are resolved here, so their parameters
// are decoded only when estimators are actually created and not on every
// recommendation cycle.
func (r *podResourceRecommender) getOrCreateEstimators(
	vpa *model.Vpa,
	policy *vhape_types.VhapePolicy,
) (*ResourceEstimators, bool, error) {
	r.mu.Lock()
	defer r.mu.Unlock()

	cached, isCached := r.estimators[vpa.ID]
	if isCached && cached.policyUID == policy.UID && cached.policyGeneration == policy.Generation {
		klog.V(4).InfoS(
			"Cached estimators found",
			"vpa", klog.KRef(vpa.ID.Namespace, vpa.ID.VpaName),
			"policy", klog.KObj(policy),
			"policyUID", policy.UID,
		)
		return cached, false, nil
	}

	cpuHeuristic, cpuHeuristicName, err := estimators.BuildHeuristic(policy.Spec.Resources.CPU.ScalingHeuristic)
	if err != nil {
		return nil, false, fmt.Errorf(
			"VhapePolicy %q: invalid spec.resources.cpu: %w",
			policy.Name, err,
		)
	}

	memoryHeuristic, memHeuristicName, err := estimators.BuildHeuristic(policy.Spec.Resources.Memory.ScalingHeuristic)
	if err != nil {
		return nil, false, fmt.Errorf(
			"VhapePolicy %q: invalid spec.resources.memory: %w",
			policy.Name, err,
		)
	}
	cpuRules, err := scalingrules.Build(policy.Spec.Resources.CPU.ScalingRules)
	if err != nil {
		return nil, false, fmt.Errorf("VhapePolicy %q: invalid spec.resources.cpu.scalingRules: %w", policy.Name, err)
	}
	memoryRules, err := scalingrules.Build(policy.Spec.Resources.Memory.ScalingRules)
	if err != nil {
		return nil, false, fmt.Errorf("VhapePolicy %q: invalid spec.resources.memory.scalingRules: %w", policy.Name, err)
	}

	if isCached {
		klog.InfoS(
			"VPA policy changed; estimators discarded",
			"vpa", klog.KRef(vpa.ID.Namespace, vpa.ID.VpaName),
			"oldPolicyUID", cached.policyUID,
			"oldPolicyGeneration", cached.policyGeneration,
			"newPolicy", klog.KObj(policy),
			"newPolicyUID", policy.UID,
			"newPolicyGeneration", policy.Generation,
		)
	}

	created := &ResourceEstimators{
		CPU: resourceEstimator{
			estimator:    cpuHeuristic.NewEstimator(model.ResourceCPU),
			scalingRules: cpuRules,
		},
		Memory: resourceEstimator{
			estimator:    memoryHeuristic.NewEstimator(model.ResourceMemory),
			scalingRules: memoryRules,
		},
		policyUID:        policy.UID,
		policyGeneration: policy.Generation,
	}

	klog.V(4).InfoS(
		"Estimators created from VhapePolicy",
		"vpa", klog.KRef(vpa.ID.Namespace, vpa.ID.VpaName),
		"policy", klog.KObj(policy),
		"policyUID", policy.UID,
		"cpuHeuristic", cpuHeuristicName,
		"memHeuristic", memHeuristicName,
		"cpuScalingRules", len(policy.Spec.Resources.CPU.ScalingRules),
		"memoryScalingRules", len(policy.Spec.Resources.Memory.ScalingRules),
	)

	r.estimators[vpa.ID] = created
	return created, true, nil
}

// recommendContainerResources calculates a full resource recommendation for one container.
func (r *podResourceRecommender) recommendContainerResources(
	containerName string,
	state *model.AggregateContainerState,
	vpa *model.Vpa,
	est *ResourceEstimators,
	containerCount int,
) (recommendation.ResourceRecommendation, error) {
	controlledResources := state.GetControlledResources()
	observedRequest := state.GetLastObservedRequest()
	if vpa == nil && (len(est.CPU.scalingRules) > 0 || len(est.Memory.scalingRules) > 0) {
		return recommendation.ResourceRecommendation{}, fmt.Errorf("VPA is nil")
	}

	var cpuRec recommendation.SingleResourceRecommendation
	if isResourceControlled(controlledResources, model.ResourceCPU) {
		cpuRec = est.CPU.estimator.GetSingleResourceRecommendation(
			containerName,
			r.calculateContainerCpuConstraints(containerCount, observedRequest[model.ResourceCPU]),
		)
		if len(est.CPU.scalingRules) > 0 {
			originalRequest, err := initialrequests.Request(vpa.Annotations, containerName, model.ResourceCPU)
			if err != nil {
				klog.ErrorS(err,
					"Skipping CPU scaling rules because the original request is unavailable",
					"vpa", klog.KRef(vpa.ID.Namespace, vpa.ID.VpaName),
					"container", containerName,
				)
			} else {
				cpuRec = scalingrules.ApplyRules(est.CPU.scalingRules, cpuRec, originalRequest)
			}
		}
	}

	var memRec recommendation.SingleResourceRecommendation
	if isResourceControlled(controlledResources, model.ResourceMemory) {
		memRec = est.Memory.estimator.GetSingleResourceRecommendation(
			containerName,
			r.calculateContainerMemoryConstraints(containerCount, observedRequest[model.ResourceMemory]),
		)
		if len(est.Memory.scalingRules) > 0 {
			originalRequest, err := initialrequests.Request(vpa.Annotations, containerName, model.ResourceMemory)
			if err != nil {
				klog.ErrorS(err,
					"Skipping memory scaling rules because the original request is unavailable",
					"vpa", klog.KRef(vpa.ID.Namespace, vpa.ID.VpaName),
					"container", containerName,
				)
			} else {
				memRec = scalingrules.ApplyRules(est.Memory.scalingRules, memRec, originalRequest)
			}
		}
	}

	rec := recommendation.ResourceRecommendation{
		Target: FilterControlledResources(model.Resources{
			model.ResourceCPU:    cpuRec.Target,
			model.ResourceMemory: memRec.Target,
		}, controlledResources),

		LowerBound: FilterControlledResources(model.Resources{
			model.ResourceCPU:    cpuRec.LowerBound,
			model.ResourceMemory: memRec.LowerBound,
		}, controlledResources),

		UpperBound: FilterControlledResources(model.Resources{
			model.ResourceCPU:    cpuRec.UpperBound,
			model.ResourceMemory: memRec.UpperBound,
		}, controlledResources),

		UncappedTarget: FilterControlledResources(model.Resources{
			model.ResourceCPU:    cpuRec.UncappedTarget,
			model.ResourceMemory: memRec.UncappedTarget,
		}, controlledResources),
	}

	klog.V(4).InfoS("Estimated container resources",
		"containerName", containerName,
		"targetCPUMillicores", rec.Target[model.ResourceCPU],
		"lowerCPUMillicores", rec.LowerBound[model.ResourceCPU],
		"upperCPUMillicores", rec.UpperBound[model.ResourceCPU],
		"uncappedTargetCPUMillicores", rec.UncappedTarget[model.ResourceCPU],
		"targetMemMB", float64(rec.Target[model.ResourceMemory])/1024/1024,
		"lowerMemMB", float64(rec.LowerBound[model.ResourceMemory])/1024/1024,
		"upperMemMB", float64(rec.UpperBound[model.ResourceMemory])/1024/1024,
		"uncappedTargetMemMB", float64(rec.UncappedTarget[model.ResourceMemory])/1024/1024,
	)

	return rec, nil
}

// calculateContainerCPUConstraints returns per-container CPU recommendation constraints.
func (r *podResourceRecommender) calculateContainerCpuConstraints(containerCount int, request model.ResourceAmount) estimators.ContainerResourceConstraints {
	if containerCount <= 0 {
		return estimators.ContainerResourceConstraints{}
	}

	minCPU := model.ResourceAmount(r.config.PodMinCPUMillicores / float64(containerCount))

	return estimators.ContainerResourceConstraints{
		Min:            minCPU,
		CurrentRequest: request,
	}
}

// calculateContainerMemoryConstraints returns per-container memory recommendation constraints.
func (r *podResourceRecommender) calculateContainerMemoryConstraints(containerCount int, request model.ResourceAmount) estimators.ContainerResourceConstraints {
	if containerCount <= 0 {
		return estimators.ContainerResourceConstraints{}
	}

	minMemory := model.ResourceAmount(
		(r.config.PodMinMemoryMb * 1024 * 1024) / float64(containerCount),
	)

	return estimators.ContainerResourceConstraints{
		Min:            minMemory,
		CurrentRequest: request,
	}
}

func isResourceControlled(resources []model.ResourceName, resourceName model.ResourceName) bool {
	for _, resource := range resources {
		if resource == resourceName {
			return true
		}
	}
	return false
}

func (r *podResourceRecommender) Free(vpaID model.VpaID) {
	r.mu.Lock()
	defer r.mu.Unlock()

	if _, found := r.estimators[vpaID]; !found {
		return
	}

	delete(r.estimators, vpaID)

	klog.V(3).InfoS(
		"VPA estimators released",
		"vpa", klog.KRef(vpaID.Namespace, vpaID.VpaName),
	)
}

func (r *podResourceRecommender) ReleaseHistory() {
	r.historyMu.Lock()
	defer r.historyMu.Unlock()

	r.namespaceHistories = nil

	if r.historyReleased {
		return
	}

	r.startupHistory = nil
	r.historyReleased = true

	klog.V(3).InfoS("Usage history read at startup released")
}

// FilterControlledResources returns estimations from 'estimation' only for resources present in 'controlledResources'.
func FilterControlledResources(estimation model.Resources, controlledResources []model.ResourceName) model.Resources {
	result := make(model.Resources)
	for _, resource := range controlledResources {
		if value, ok := estimation[resource]; ok {
			result[resource] = value
		}
	}
	return result
}

// MapToListOfRecommendedContainerResources converts the map into a stable sorted list.
func MapToListOfRecommendedContainerResources(resources RecommendedPodResources, format RecommendationFormat) *vpa_types.RecommendedPodResources {
	containerResources := make([]vpa_types.RecommendedContainerResources, 0, len(resources))
	containerNames := make([]string, 0, len(resources))
	for containerName := range resources {
		containerNames = append(containerNames, containerName)
	}
	sort.Strings(containerNames)
	for _, name := range containerNames {
		containerResources = append(containerResources, vpa_types.RecommendedContainerResources{
			ContainerName:  name,
			Target:         model.ResourcesAsResourceList(resources[name].Target, format.HumanizeMemory, format.RoundCPUMillicores, format.RoundMemoryBytes),
			LowerBound:     model.ResourcesAsResourceList(resources[name].LowerBound, format.HumanizeMemory, format.RoundCPUMillicores, format.RoundMemoryBytes),
			UpperBound:     model.ResourcesAsResourceList(resources[name].UpperBound, format.HumanizeMemory, format.RoundCPUMillicores, format.RoundMemoryBytes),
			UncappedTarget: model.ResourcesAsResourceList(resources[name].UncappedTarget, format.HumanizeMemory, format.RoundCPUMillicores, format.RoundMemoryBytes),
		})
	}
	return &vpa_types.RecommendedPodResources{
		ContainerRecommendations: containerResources,
	}
}
