/**
 * A file's name and its extension, which a rename never changes ("…").
 * Only a media format's ending is one, as on the server (`back/app/services/media_types.py`, `renamed_file`):
 * "trip v2.5" is a whole name.
 */
const EXTENSION = /\.(?:jpe?g|jfif|png|webp|gif|heic|heif|avif|bmp|tiff?|mp4|m4v|mov|webm|avi|mkv|mp3|mpga|m4a|wav|ogg|oga|opus|aac|flac)$/i

export const FILE_NAME_MAX = 255

export function splitFileName(fileName: string): { name: string; extension: string } {
  const extension = EXTENSION.exec(fileName)?.[0] ?? ""
  return { name: extension ? fileName.slice(0, -extension.length) : fileName, extension }
}
