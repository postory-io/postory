FROM node:22-alpine AS base
WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1

FROM base AS deps
RUN apk add --no-cache libc6-compat
COPY package.json package-lock.json ./
# No package runs a script of its own here; sharp alone needs its binding linked.
RUN npm ci --ignore-scripts && npm rebuild sharp

FROM base AS builder
COPY --from=deps /app/node_modules ./node_modules
COPY . .
# Nothing of one installation is built in: its address, files and sign-in apps are read when the server starts
# (src/edition/runtimeConfig.ts, runtime-images.cjs), so one image serves any domain.
ENV NEXT_PUBLIC_API_URL=/
RUN node scripts/patch-next-image-socket.mjs
# The type check first and alone, then the build without its own: together they need twice the memory.
RUN npx next typegen && NODE_OPTIONS=--max-old-space-size=3072 node scripts/typecheck-build.mjs
RUN POSTORY_TYPECHECKED=1 POSTORY_BUILD_CPUS=2 npm run build
# Next writes its config into server.js as one line; it goes through runtime-images.cjs first. A Next that writes it
# otherwise fails here, not on a server whose pictures stop loading.
RUN node -e 'const fs = require("fs"); const f = ".next/standalone/server.js"; const s = fs.readFileSync(f, "utf8"); \
      const t = s.replace(/^const nextConfig = (\{.*\})$/m, "const nextConfig = require(\"./runtime-images.cjs\")($1)"); \
      if (t === s) { console.error("server.js: no config line to wire"); process.exit(1); } fs.writeFileSync(f, t)' \
    && cp runtime-images.cjs .next/standalone/

FROM base
ENV NODE_ENV=production HOSTNAME=0.0.0.0 PORT=3000
RUN addgroup -S -g 1001 nodejs && adduser -S -u 1001 -G nodejs nextjs && install -d -o nextjs -g nodejs .next
COPY --from=builder /app/public ./public
COPY --from=builder --chown=nextjs:nodejs /app/.next/standalone ./
COPY --from=builder --chown=nextjs:nodejs /app/.next/static ./.next/static
USER nextjs
EXPOSE 3000
CMD ["node", "server.js"]
