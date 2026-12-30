"""Read and scale individual frames for the snapshot grid."""
import cv2


class VideoScreenshot:
    def __init__(self, path):
        self.cap = cv2.VideoCapture(path)
        self.frames = int(self.cap.get(cv2.CAP_PROP_FRAME_COUNT))

    def grab(self, percent, resize):
        self.cap.set(cv2.CAP_PROP_POS_FRAMES, int(self.frames * percent / 100))
        ok, image = self.cap.read()
        if not ok:
            return None
        height, width = image.shape[:2]
        scale = min(resize[0] / width, resize[1] / height)
        if scale >= 1:
            return image
        size = max(1, int(width * scale)), max(1, int(height * scale))
        return cv2.resize(image, size)
