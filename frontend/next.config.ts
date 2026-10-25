import type { NextConfig } from "next";

const config: NextConfig = {
  poweredByHeader: false,
  // proxy.ts strips trailing slashes for app pages itself and leaves them on /admin (Flask-Admin's URLs need them).
  skipTrailingSlashRedirect: true,
};

export default config;
