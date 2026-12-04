/*
Copyright 2017 The Kubernetes Authors.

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
	"sync"
	"time"

	"k8s.io/klog/v2"

	vpaautoscalingv1 "k8s.io/autoscaler/vertical-pod-autoscaler/pkg/apis/autoscaling.k8s.io/v1"
	vhape_types "k8s.io/autoscaler/vertical-pod-autoscaler/pkg/apis/autoscaling.vhape.io/v1alpha1"
	vpa_api "k8s.io/autoscaler/vertical-pod-autoscaler/pkg/client/clientset/versioned/typed/autoscaling.k8s.io/v1"
	"k8s.io/autoscaler/vertical-pod-autoscaler/pkg/recommender/checkpoint"
	"k8s.io/autoscaler/vertical-pod-autoscaler/pkg/recommender/input"
	"k8s.io/autoscaler/vertical-pod-autoscaler/pkg/recommender/logic"
	"k8s.io/autoscaler/vertical-pod-autoscaler/pkg/recommender/model"
	"k8s.io/autoscaler/vertical-pod-autoscaler/pkg/target"
	controllerfetcher "k8s.io/autoscaler/vertical-pod-autoscaler/pkg/target/controller_fetcher"
	metrics_recommender "k8s.io/autoscaler/vertical-pod-autoscaler/pkg/utils/metrics/recommender"
	vpa_utils "k8s.io/autoscaler/vertical-pod-autoscaler/pkg/utils/vpa"
)

// Recommender recommend resources for certain containers, based on utilization periodically got from metrics api.
type Recommender interface {
	// RunOnce performs one iteration of recommender duties followed by update of recommendations in VPA objects.
	RunOnce()
	// GetClusterState returns ClusterState used by Recommender
	GetClusterState() model.ClusterState
	// GetClusterStateFeeder returns ClusterStateFeeder used by Recommender
	GetClusterStateFeeder() input.ClusterStateFeeder
	// UpdateVPAs computes recommendations and sends VPAs status updates to API Server
	UpdateVPAs()
	// MaintainCheckpoints stores current checkpoints in API Server and garbage collect old ones
	// MaintainCheckpoints writes checkpoints for at least `update-worker-count` number of VPAs.
	// Checkpoints are written until ctx permits or all checkpoints are written.
	MaintainCheckpoints(ctx context.Context)
}

type recommender struct {
	clusterState                  model.ClusterState
	clusterStateFeeder            input.ClusterStateFeeder
	checkpointWriter              checkpoint.CheckpointWriter
	checkpointsGCInterval         time.Duration
	checkpointsWriteTimeout       time.Duration
	controllerFetcher             controllerfetcher.ControllerFetcher
	targetFetcher                 target.VpaTargetSelectorFetcher
	lastCheckpointGC              time.Time
	vpaClient                     vpa_api.VerticalPodAutoscalersGetter
	podResourceRecommender        logic.PodResourceRecommender
	recommendationFormat          logic.RecommendationFormat
	useCheckpoints                bool
	lastAggregateContainerStateGC time.Time
	recommendationPostProcessor   []RecommendationPostProcessor
	updateWorkerCount             int
}

func (r *recommender) GetClusterState() model.ClusterState {
	return r.clusterState
}

func (r *recommender) GetClusterStateFeeder() input.ClusterStateFeeder {
	return r.clusterStateFeeder
}

func processVPAUpdate(r *recommender, vpa *model.Vpa, observedVpa *vpaautoscalingv1.VerticalPodAutoscaler) {
	if err := r.ensureInitialRequestsAnnotation(context.Background(), observedVpa); err != nil {
		klog.ErrorS(err, "Failed to persist initial workload requests", "vpa", klog.KObj(observedVpa))
	}

	resources, err := r.podResourceRecommender.GetRecommendedPodResources(
		GetContainerNameToAggregateStateMap(vpa),
		vpa,
		r.clusterState.GetMatchingPods(vpa),
	)

	if err != nil {
		klog.Errorf(
			"Failed to get resource recommendation for VPA %q/%q: %v",
			observedVpa.Namespace,
			observedVpa.Name,
			err,
		)
		return
	}

	had := vpa.HasRecommendation()

	listOfResourceRecommendation := logic.MapToListOfRecommendedContainerResources(resources, r.recommendationFormat)

	for _, postProcessor := range r.recommendationPostProcessor {
		listOfResourceRecommendation = postProcessor.Process(observedVpa, listOfResourceRecommendation)
	}

	vpa.UpdateRecommendation(listOfResourceRecommendation)
	if vpa.HasRecommendation() && !had {
		metrics_recommender.ObserveRecommendationLatency(vpa.Created)
	}
	hasMatchingPods := vpa.PodCount > 0
	vpa.UpdateConditions(hasMatchingPods)
	if err := r.clusterState.RecordRecommendation(vpa, time.Now()); err != nil {
		klog.V(0).InfoS("", "err", err)
		if klog.V(4).Enabled() {
			pods := r.clusterState.GetMatchingPods(vpa)
			if len(pods) != vpa.PodCount {
				klog.ErrorS(nil, "ClusterState pod count and matching pods disagree for VPA", "vpa", klog.KRef(vpa.ID.Namespace, vpa.ID.VpaName), "podCount", vpa.PodCount, "matchingPods", pods)
			}
			klog.InfoS("VPA dump", "vpa", vpa, "hasMatchingPods", hasMatchingPods, "podCount", vpa.PodCount, "matchingPods", pods)
		}
	}

	_, err = vpa_utils.UpdateVpaStatusIfNeeded(
		r.vpaClient.VerticalPodAutoscalers(vpa.ID.Namespace), vpa.ID.VpaName, vpa.AsStatus(), &observedVpa.Status)
	if err != nil {
		klog.ErrorS(err, "Cannot update VPA", "vpa", klog.KRef(vpa.ID.Namespace, vpa.ID.VpaName))
	}
}

// vpaRef returns the identity of a VPA and its target, as used in metric labels.
func vpaRef(vpa *vpaautoscalingv1.VerticalPodAutoscaler) metrics_recommender.VPARef {
	ref := metrics_recommender.VPARef{Namespace: vpa.Namespace, Name: vpa.Name}
	if vpa.Spec.TargetRef != nil {
		ref.TargetAPIVersion = vpa.Spec.TargetRef.APIVersion
		ref.TargetKind = vpa.Spec.TargetRef.Kind
		ref.TargetName = vpa.Spec.TargetRef.Name
	}
	return ref
}

// UpdateVPAs update VPA CRD objects' status.
func (r *recommender) UpdateVPAs() {
	cnt := metrics_recommender.NewObjectCounter()
	defer cnt.Observe()

	// Create a channel to send VPA updates to workers
	vpaUpdates := make(chan *vpaautoscalingv1.VerticalPodAutoscaler, len(r.clusterState.ObservedVPAs()))

	// Create a wait group to wait for all workers to finish
	var wg sync.WaitGroup

	// Start workers
	for i := 0; i < r.updateWorkerCount; i++ {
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
				processVPAUpdate(r, vpa, observedVpa)
				cnt.Add(vpa)
			}
		})
	}

	// Send VPA updates to the workers
	for _, observedVpa := range r.clusterState.ObservedVPAs() {
		vpaUpdates <- observedVpa
	}

	// Close the channel to signal workers to stop
	close(vpaUpdates)

	// Wait for all workers to finish
	wg.Wait()

	recordRecommendations(r.clusterState)
}

// recordRecommendations exports the recommendation of every VPA, as written to
// its status, and the VhapePolicy each VPA references. It runs after all
// workers finish and only touches memory, so the gauges are empty only for the
// instant between the reset and the new values.
func recordRecommendations(clusterState model.ClusterState) {
	metrics_recommender.ResetRecommendations()

	vpas := clusterState.VPAs()
	for _, observedVpa := range clusterState.ObservedVPAs() {
		ref := vpaRef(observedVpa)
		// The policy is exported even before the VPA has a recommendation, so a
		// workload stuck without one can still be traced to its policy.
		metrics_recommender.RecordWorkloadPolicy(ref, observedVpa.Annotations[vhape_types.VhapePolicyAnnotation])

		vpa, found := vpas[model.VpaID{Namespace: observedVpa.Namespace, VpaName: observedVpa.Name}]
		if !found {
			continue
		}
		metrics_recommender.RecordRecommendation(ref, vpa.AsStatus().Recommendation)
	}
}

func (r *recommender) MaintainCheckpoints(ctx context.Context) {
	if r.useCheckpoints {
		r.checkpointWriter.StoreCheckpoints(ctx, r.updateWorkerCount)

		if time.Since(r.lastCheckpointGC) > r.checkpointsGCInterval {
			r.lastCheckpointGC = time.Now()
			r.clusterStateFeeder.GarbageCollectCheckpoints(ctx)
		}
	}
}

func (r *recommender) RunOnce() {
	timer := metrics_recommender.NewExecutionTimer()
	defer timer.ObserveTotal()

	ctx := context.Background()

	klog.V(3).InfoS("----------------------------------------------------------------")
	klog.V(3).InfoS("Recommender Run")

	r.loadVPAs(ctx)
	timer.ObserveStep("LoadVPAs")

	r.clusterStateFeeder.LoadPods()
	timer.ObserveStep("LoadPods")

	r.clusterStateFeeder.LoadRealTimeMetrics(ctx)
	timer.ObserveStep("LoadMetrics")
	klog.V(3).InfoS("ClusterState is tracking", "pods", len(r.clusterState.Pods()), "vpas", len(r.clusterState.VPAs()))

	r.UpdateVPAs()
	timer.ObserveStep("UpdateVPAs")

	// The usage history held for this cycle is released once it is done.
	r.podResourceRecommender.ReleaseHistory()

	stepCtx, cancelFunc := context.WithDeadline(ctx, time.Now().Add(r.checkpointsWriteTimeout))
	defer cancelFunc()
	r.MaintainCheckpoints(stepCtx)
	timer.ObserveStep("MaintainCheckpoints")

	r.clusterState.RateLimitedGarbageCollectAggregateCollectionStates(ctx, time.Now(), r.controllerFetcher)
	timer.ObserveStep("GarbageCollect")
	klog.V(3).InfoS("ClusterState is tracking", "aggregateContainerStates", r.clusterState.StateMapSize())
}

// RecommenderFactory makes instances of Recommender.
type RecommenderFactory struct {
	ClusterState model.ClusterState

	ClusterStateFeeder     input.ClusterStateFeeder
	ControllerFetcher      controllerfetcher.ControllerFetcher
	TargetFetcher          target.VpaTargetSelectorFetcher
	CheckpointWriter       checkpoint.CheckpointWriter
	PodResourceRecommender logic.PodResourceRecommender
	RecommendationFormat   logic.RecommendationFormat
	VpaClient              vpa_api.VerticalPodAutoscalersGetter

	RecommendationPostProcessors []RecommendationPostProcessor

	CheckpointsGCInterval   time.Duration
	CheckpointsWriteTimeout time.Duration
	UseCheckpoints          bool
	UpdateWorkerCount       int
}

func (r *recommender) loadVPAs(ctx context.Context) {
	// Snapshot the currently tracked VPAs so removed or replaced objects can be
	// identified after the cluster state is reconciled.
	trackedVPAs := make(map[model.VpaID]*model.Vpa, len(r.clusterState.VPAs()))
	for vpaID, vpa := range r.clusterState.VPAs() {
		trackedVPAs[vpaID] = vpa
	}

	// Reconcile the cluster state with the latest VPA objects.
	r.clusterStateFeeder.LoadVPAs(ctx)

	currentVPAs := r.clusterState.VPAs()

	// Release estimators for VPAs that were removed or recreated during reconciliation.
	for vpaID, trackedVPA := range trackedVPAs {
		currentVPA, found := currentVPAs[vpaID]
		if !found || currentVPA != trackedVPA {
			r.podResourceRecommender.Free(vpaID)
		}
	}
}

// Make creates a new recommender instance,
// which can be run in order to provide continuous resource recommendations for containers.
func (c RecommenderFactory) Make() Recommender {
	recommender := &recommender{
		clusterState:                  c.ClusterState,
		clusterStateFeeder:            c.ClusterStateFeeder,
		checkpointWriter:              c.CheckpointWriter,
		checkpointsGCInterval:         c.CheckpointsGCInterval,
		checkpointsWriteTimeout:       c.CheckpointsWriteTimeout,
		controllerFetcher:             c.ControllerFetcher,
		targetFetcher:                 c.TargetFetcher,
		useCheckpoints:                c.UseCheckpoints,
		vpaClient:                     c.VpaClient,
		podResourceRecommender:        c.PodResourceRecommender,
		recommendationFormat:          c.RecommendationFormat,
		recommendationPostProcessor:   c.RecommendationPostProcessors,
		lastAggregateContainerStateGC: time.Now(),
		lastCheckpointGC:              time.Now(),
		updateWorkerCount:             c.UpdateWorkerCount,
	}
	klog.V(3).InfoS("New Recommender created", "recommender", recommender)
	return recommender
}
