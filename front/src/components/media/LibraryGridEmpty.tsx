"use client"

import { FilterX, ImageOff, Search, Upload } from "lucide-react"
import { useIntl } from "react-intl"

import { Button } from "@/components/ui/button"
import { EmptyState } from "@/components/ui/empty-state"
import { apiErrorText } from "@/lib/apiErrorText"

import type { LibraryView } from "./useLibraryView"
import type { MediaLibraryState } from "./useMediaLibrary"

interface Props {
  library: MediaLibraryState
  view: LibraryView
  /** No folder yet: General is the whole library. */
  generalOnly: boolean
  /** The folder on screen by name (General too), when there are folders: a name search looks in it alone. */
  searchedIn?: string
  uploadsPaused: boolean
  onUpload: () => void
}

/** Over files still on screen: the chosen view, or its next page, did not load. */
export function LibraryLoadFailed({ library }: { library: MediaLibraryState }) {
  const intl = useIntl()
  return (
    <p className="flex flex-wrap items-center gap-2 text-sm text-dim" role="alert">
      {intl.formatMessage({ id: "media_library.load_failed", defaultMessage: "Couldn't load your library" })}
      <Button type="button" variant="outline" size="sm" onClick={library.retry}>
        {intl.formatMessage({ id: "media_library.retry", defaultMessage: "Try again" })}
      </Button>
    </p>
  )
}

/** What the library grid shows with no file to show: the load error, no filter or name match, or an empty folder. */
export function LibraryGridEmpty({ library, view, generalOnly, searchedIn, uploadsPaused, onUpload }: Props) {
  const intl = useIntl()
  if (library.error) {
    return (
      <EmptyState
        size="compact"
        icon={ImageOff}
        title={intl.formatMessage({ id: "media_library.load_failed", defaultMessage: "Couldn't load your library" })}
        description={apiErrorText(library.error, intl)}
        action={
          <Button variant="outline" size="sm" onClick={library.reload}>
            {intl.formatMessage({ id: "media_library.retry", defaultMessage: "Try again" })}
          </Button>
        }
      />
    )
  }
  if (view.filtered) {
    return (
      <EmptyState
        size="compact"
        icon={FilterX}
        title={intl.formatMessage({ id: "media_library.no_filter_match", defaultMessage: "No files match these filters" })}
        action={
          <Button variant="outline" size="sm" onClick={view.clearFilters}>
            {intl.formatMessage({ id: "media_library.clear_filters_action", defaultMessage: "Clear filters" })}
          </Button>
        }
      />
    )
  }
  if (library.query.trim()) {
    return <EmptyState size="compact" icon={Search}
      title={searchedIn
        ? intl.formatMessage({ id: "media_library.no_match_in", defaultMessage: "No file in {folder} matches that name" }, { folder: searchedIn })
        : intl.formatMessage({ id: "media_library.no_match", defaultMessage: "No file matches that name" })} />
  }
  return (
    <EmptyState
      size="compact"
      icon={ImageOff}
      title={
        library.folderId
          ? intl.formatMessage({ id: "media_library.folder_empty", defaultMessage: "This folder is empty" })
          : generalOnly
          ? intl.formatMessage({ id: "media_library.empty", defaultMessage: "Your library is empty" })
          : intl.formatMessage({ id: "media_library.root_empty", defaultMessage: "General is empty" })
      }
      description={
        library.folderId
          ? intl.formatMessage({ id: "media_library.folder_empty_hint", defaultMessage: "Upload files here or move files from another folder." })
          : intl.formatMessage({
              id: "media_library.empty_hint",
              defaultMessage: "Upload files here or add them to a post. They will be ready to reuse.",
            })
      }
      action={
        <Button size="sm" onClick={onUpload} disabled={uploadsPaused}>
          <Upload className="size-4" aria-hidden />
          {intl.formatMessage({ id: "media_library.upload", defaultMessage: "Upload files" })}
        </Button>
      }
    />
  )
}
