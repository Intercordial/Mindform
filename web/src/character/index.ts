// Public surface of the character layer. It depends only on three.js,
// @pixiv/three-vrm and the protocol's type names, never on the room, so the
// desktop pet can render a single avatar on a transparent canvas with it.
export { Avatar, type Arrival, type AvatarOptions, type LookTarget, type MouthShape } from './avatar';
export { loadVRM, tintHair, type LoadedVRM } from './loader';
export { AvatarOverlay, OverlayLayer, type OverlayStyle } from './overlay';
export { audioSpeechTiming, speechTiming, type SpeechTiming } from './speech';
export { GESTURE_CLIPS, GESTURE_NAMES, type GestureName } from './gestures';
export { ACTIVITY_NAMES, type ActivityName } from './activities';
export { loadMotionLibrary, type MotionLibrary } from './motion-library';
