/**
 * A user's label on posts (the UI says "tags"). `color` is a
 * palette TOKEN of `globals.css` (`back/contracts/post_label_colors.json`),
 * never a hex: draw it as `var(--<color>)`.
 */
export interface PostLabel {
  id: string
  name: string
  color: string
}

/** `GET /api/post-labels`: the user's labels and the tokens a label may take. */
export interface PostLabelList {
  labels: PostLabel[]
  colors: string[]
  defaultColor: string
}
