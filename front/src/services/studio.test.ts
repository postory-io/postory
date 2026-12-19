import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { deleteStudioProject, listStudioProjects, renameStudioProject } from "./studio";
import { api } from "@/test/msw/base";
import { captureRequests } from "@/test/msw/record";
import { server } from "@/test/msw/server";

const FORMATTER_ID = "5e551011-0000-4000-8000-000000000021";

describe("Studio project service", () => {
  it("maps a project page, leaving out a Formatter row (the page is gone)", async () => {
    server.use(
      http.get(api("/api/studio/projects"), () =>
        HttpResponse.json({
          projects: [
            {
              id: "ai-1",
              type: "ai",
              title: "Launch ideas",
              preview: "Write launch options",
              accounts: [
                { id: "acc-1", platform: "x", username: "postory", display_name: "Postory", avatar_url: null },
              ],
              activity_state: "idle",
              is_public: true,
              created_at: "2026-08-22T10:00:00Z",
              updated_at: "2026-08-22T11:00:00Z",
            },
            {
              id: FORMATTER_ID,
              type: "formatter",
              title: "Launch draft",
              preview: "A clearer launch post",
              accounts: [],
              activity_state: "idle",
              created_at: "2026-08-22T12:00:00Z",
              updated_at: "2026-08-22T12:01:00Z",
            },
          ],
          next_cursor: "cursor-2",
          has_more: true,
        }),
      ),
    );

    await expect(listStudioProjects({ limit: 20, query: "launch" })).resolves.toEqual({
      projects: [
        {
          id: "ai-1",
          kind: "ai",
          title: "Launch ideas",
          preview: "Write launch options",
          accounts: [
            { id: "acc-1", platform: "x", username: "postory", displayName: "Postory", avatarUrl: null },
          ],
          activityState: "idle",
          isPublic: true,
          createdAt: "2026-08-22T10:00:00Z",
          updatedAt: "2026-08-22T11:00:00Z",
        },
      ],
      nextCursor: "cursor-2",
      hasMore: true,
    });
  });

  it("renames and deletes a chat on its real endpoints", async () => {
    const requests = captureRequests();
    server.use(
      http.patch(api("/api/studio/ai-projects/5e551011-0000-4000-8000-000000000023/title"), () =>
        HttpResponse.json({
          id: "5e551011-0000-4000-8000-000000000023",
          type: "ai",
          title: "Renamed AI project",
        }),
      ),
      http.delete(api("/api/sessions/5e551011-0000-4000-8000-000000000023"), () =>
        new HttpResponse(null, { status: 204 }),
      ),
    );

    await renameStudioProject("ai", "5e551011-0000-4000-8000-000000000023", "Renamed AI project");
    await deleteStudioProject("ai", "5e551011-0000-4000-8000-000000000023");

    const aiRename = (await requests.matching("/api/studio/ai-projects/5e551011-0000-4000-8000-000000000023/title"))[0];
    expect(aiRename.jsonBody).toEqual({ title: "Renamed AI project" });
    expect(await requests.matching("/api/sessions/5e551011-0000-4000-8000-000000000023")).toHaveLength(1);
  });
});
