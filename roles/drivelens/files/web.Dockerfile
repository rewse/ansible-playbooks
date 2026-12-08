# Builds the DriveLens web app from an upstream checkout and exports only the
# built files. npm and the packages' install scripts run as the image's node
# user inside this build, never on the host.
ARG NODE_IMAGE
FROM ${NODE_IMAGE} AS build
# The cooldown npm applies when it resolves packages, matching the one the
# other roles pass to npm.
ARG NPM_CONFIG_BEFORE
ENV NPM_CONFIG_BEFORE=${NPM_CONFIG_BEFORE}
RUN install -d -o node -g node /src/app
COPY --chown=node:node app/ /src/app/
WORKDIR /src/app
USER node
RUN npm ci
RUN npm run build:web
FROM scratch
COPY --from=build /src/app/dist-web/ /
