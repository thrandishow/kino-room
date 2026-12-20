FROM golang:1.26-alpine AS build
WORKDIR /src
COPY go.mod go.sum ./
RUN go mod download && go mod verify
COPY *.go ./
COPY web/ ./web/
COPY static/ ./static/
RUN CGO_ENABLED=0 go build -mod=readonly -trimpath -ldflags="-s -w" -o /out/kino-room .

FROM alpine:3.23
# Videos use disk-backed /tmp; no source tree or compiler in the final image.
COPY --from=build /out/kino-room /usr/local/bin/kino-room
COPY licenses/ /usr/share/licenses/kino-room/
USER 10001:10001
EXPOSE 8765
ENTRYPOINT ["/usr/local/bin/kino-room"]
CMD ["-listen", "0.0.0.0:8765"]
