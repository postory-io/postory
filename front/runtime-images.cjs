// The picture resizer reads only listed hosts, and this server's own files stand at an address known only when it
// starts (MEDIA_URL, from R2_PUBLIC_URL), never when the image was built. The image's server.js hands its config
// through here (the Dockerfile wires it), so that host joins the list and one image serves any address.
module.exports = function withRuntimeImages(config) {
  const address = process.env.MEDIA_URL;
  if (!address) return config;
  const url = new URL(address);
  const own = {
    protocol: url.protocol === "http:" ? "http" : "https",
    hostname: url.hostname,
    port: url.port,
    pathname: `${url.pathname.replace(/\/$/, "")}/**`,
  };
  const images = config.images || {};
  return { ...config, images: { ...images, remotePatterns: [own, ...(images.remotePatterns || [])] } };
};
