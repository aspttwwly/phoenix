// Crop the existing 500-unit artwork without sampling another mathematical model.
// The corner windows overlap around the original centre so a rotating line does
// not spend a turn disappearing into an empty outer corner.
const frame = (id, x, y, size, labelZh, labelEn) => Object.freeze({
  id, x, y, size, viewBox: `${x} ${y} ${size} ${size}`, labelZh, labelEn,
})

export const GEOMETRY_FRAMES = Object.freeze([
  frame('full', 0, 0, 500, '整体', 'Full form'),
  frame('upper-left', 0, 0, 300, '左上局部', 'Upper-left detail'),
  frame('lower-left', 0, 200, 300, '左下局部', 'Lower-left detail'),
  frame('upper-right', 200, 0, 300, '右上局部', 'Upper-right detail'),
  frame('lower-right', 200, 200, 300, '右下局部', 'Lower-right detail'),
])

export function geometryFrame(value = 'full') {
  return GEOMETRY_FRAMES.find(item => item.id === value) || GEOMETRY_FRAMES[0]
}
