import adsk.fusion
from dataclasses import dataclass, field

from .fusion_util import *
from .fusion_brep_util import *


@dataclass
class _BooleanOperations:
	targetBody: adsk.fusion.BRepBody
	operations: list[BooleanOperation] = field(default_factory=list)


class BaseCombines:
	def __init__(self):
		self._opsByTargetBodyId: dict[str, _BooleanOperations] = {}

	def add(self, booleanOperation: BooleanOperation):
		self.addTargetBody(booleanOperation.targetBody).operations.append(booleanOperation)

	def addTargetBody(self, targetBody: adsk.fusion.BRepBody):
		# Use the native body's revisionId so proxy and native objects for the same
		# underlying body always map to the same entry.
		nativeBody = targetBody.nativeObject or targetBody
		return self._opsByTargetBodyId.setdefault(
			nativeBody.revisionId, _BooleanOperations(targetBody))

	def createOrUpdate(self,
		existingFeatures: list[adsk.fusion.Feature],
		allowFeatureCreationAndDeletion
	) -> list[adsk.fusion.Feature]:
		orderedOpsByTargetBodyId: dict[str, _BooleanOperations] = {}
		existingFeaturesByTargetBodyId: dict[str, tuple[
			adsk.fusion.BaseFeature,  # base feature containing the tool body
			adsk.fusion.CombineFeature,  # join feature
			adsk.fusion.CombineFeature  # intersect feature
		]] = {}
		resultingFeatures = []  # existing plus any new features

		# Examine existing features in triples.
		for baseFeature, joinFeature, intersectFeature in zip(* [iter(existingFeatures)] * 3):
			targetBody = joinFeature.targetBody
			targetBodyId = targetBody.revisionId
			ops = self._opsByTargetBodyId.get(targetBodyId)
			if not ops and allowFeatureCreationAndDeletion:
				# Delete the features associated with the unknown target body.
				intersectFeature.deleteMe()
				joinFeature.deleteMe()
				baseFeature.deleteMe()
			else:
				# Add operations to this target body.
				orderedOpsByTargetBodyId[targetBodyId] = ops or _BooleanOperations(targetBody)

				# Add the existing features related this target body.
				existingFeaturesByTargetBodyId.setdefault(targetBodyId, (
					baseFeature, joinFeature, intersectFeature))

		if allowFeatureCreationAndDeletion:
			# Add operations to any target bodies that don't have existing features.
			for targetBodyId, ops in self._opsByTargetBodyId.items():
				orderedOpsByTargetBodyId[targetBodyId] = ops

		# Create or update the features for each target body.
		for targetBodyId, ops in orderedOpsByTargetBodyId.items():
			# Get existing features (if any).
			baseFeature, joinFeature, intersectFeature = existingFeaturesByTargetBodyId.get(
				targetBodyId, (None, None, None))

			# Resolve proxy to native body so we can find the owning component.
			# When a body is selected through an occurrence (sub-component), face.body
			# returns a proxy whose geometry is in world space. The native object is the
			# actual body living in the component's local coordinate system.
			targetBody = ops.targetBody
			nativeTargetBody = targetBody.nativeObject or targetBody
			component = nativeTargetBody.parentComponent
			baseFeatures = component.features.baseFeatures
			combineFeatures = component.features.combineFeatures

			# Modify a copy of the original target body.
			modifiedTargetBody = tempBrepMgr.copy(targetBody)
			for operation in ops.operations:
				tempBrepMgr.booleanOperation(
					modifiedTargetBody, operation.toolBody, operation.operation)

			# If the target body is a proxy (body in a sub-component accessed from the
			# root), tempBrepMgr.copy() produces geometry in world space.  Invert the
			# occurrence transform to bring it back into the component's local space
			# before writing it into the base feature.
			assemblyContext = targetBody.assemblyContext
			if assemblyContext:
				occurrenceTransform = assemblyContext.transform
				occurrenceTransform.invert()
				tempBrepMgr.transform(modifiedTargetBody, occurrenceTransform)

			# Create or update the BaseFeature.
			if baseFeature:
				# Update the existing BaseFeature.
				baseFeature.timelineObject.rollTo(rollBefore = False)
				baseFeature.startEdit()
				baseFeature.updateBody(baseFeature.bodies[0], modifiedTargetBody)
				baseFeature.finishEdit()
			else:
				# Create a new BaseFeature.
				initialDummyBody = aContainingBody(modifiedTargetBody)
				if resultingFeatures:
					resultingFeatures[-1].timelineObject.rollTo(rollBefore = False)
				baseFeature = baseFeatures.add()
				baseFeature.startEdit()
				component.bRepBodies.add(initialDummyBody, baseFeature)
				baseFeature.updateBody(baseFeature.bodies[0], modifiedTargetBody)
				baseFeature.finishEdit()
			baseFeature.sourceBodies[0].name = nativeTargetBody.name + ' *'
			resultingFeatures.append(baseFeature)

			# Create the CombineFeatures (if they don't exist yet).
			tools = newObjectCollection(baseFeature.bodies)
			for combineFeature, operation, isKeepToolBodies in [
				(joinFeature, adsk.fusion.FeatureOperations.JoinFeatureOperation, True),
				(intersectFeature, adsk.fusion.FeatureOperations.IntersectFeatureOperation, False),
			]:
				if combineFeature:
					if combineFeature.targetBody != nativeTargetBody:
						combineFeature.targetBody = nativeTargetBody
				else:
					# Create a new CombineFeature.
					resultingFeatures[-1].timelineObject.rollTo(rollBefore = False)
					combineInput = combineFeatures.createInput(nativeTargetBody, tools)
					combineInput.operation = operation
					combineInput.isKeepToolBodies = isKeepToolBodies
					combineFeature = combineFeatures.add(combineInput)
				resultingFeatures.append(combineFeature)

		return resultingFeatures
