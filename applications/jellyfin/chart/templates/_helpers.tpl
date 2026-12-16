{{- define "chart.name" -}}
{{ .Chart.Name }}
{{- end }}

{{- define "chart.labels" -}}
app.kubernetes.io/name: {{ .name }}
app.kubernetes.io/instance: {{ .root.Release.Name }}
{{- end }}

{{- define "chart.image" -}}
{{ .repository }}:{{ .tag }}
{{- end }}

{{- define "chart.podSecurityContext" -}}
runAsNonRoot: true
runAsUser: 1000
runAsGroup: 1000
fsGroup: 1000
fsGroupChangePolicy: OnRootMismatch
seccompProfile:
  type: RuntimeDefault
{{- end }}

{{- define "chart.containerSecurityContext" -}}
allowPrivilegeEscalation: false
capabilities:
  drop:
    - ALL
{{- end }}

{{- define "chart.probe" -}}
{{- if .probePath }}
httpGet:
  path: {{ .probePath }}
  port: http
{{- else }}
tcpSocket:
  port: http
{{- end }}
{{- end }}

{{- define "chart.secretEnv" -}}
- name: {{ .name }}
  valueFrom:
    secretKeyRef:
      name: {{ .secret }}
      key: {{ .key | default .name }}
{{- end }}

{{- define "chart.env" -}}
- name: TZ
  value: {{ .Values.timezone | quote }}
- name: ARR_USERNAME
  value: admin
{{ include "chart.secretEnv" (dict "name" "ARR_PASSWORD" "secret" .Values.secrets.arr) }}
- name: JELLYFIN_URL
  value: http://jellyfin:{{ .Values.jellyfin.port }}
- name: JELLYFIN_PUBLIC_URL
  value: https://{{ .Values.jellyfin.publicHosts.jellyfin.host }}
- name: JELLYFIN_KNOWN_PROXIES
  value: {{ join "," .Values.jellyfin.knownProxies | quote }}
- name: JELLYFIN_SERVER_NAME
  value: {{ .Values.jellyfin.serverName | quote }}
{{ include "chart.secretEnv" (dict "name" "JELLYFIN_ADMIN_USERNAME" "secret" .Values.secrets.jellyfin) }}
{{ include "chart.secretEnv" (dict "name" "JELLYFIN_ADMIN_PASSWORD" "secret" .Values.secrets.jellyfin) }}
- name: SEERR_URL
  value: http://seerr:{{ .Values.seerr.servicePort }}
- name: SEERR_PUBLIC_URL
  value: https://seerr.{{ .Values.tailnet }}
{{ include "chart.secretEnv" (dict "name" "SEERR_API_KEY" "secret" .Values.secrets.jellyfin) }}
{{- range $name, $app := .Values.arr }}
{{- $prefix := upper $name }}
- name: {{ $prefix }}_URL
  value: http://{{ $name }}:{{ $app.port }}
- name: {{ $prefix }}_HOST
  value: {{ $name }}
- name: {{ $prefix }}_PORT
  value: {{ $app.port | quote }}
- name: {{ $prefix }}_PUBLIC_URL
  value: https://{{ $name }}.{{ $.Values.tailnet }}
{{- if $app.apiKey }}
{{ include "chart.secretEnv" (dict "name" (printf "%s_API_KEY" $prefix) "secret" $.Values.secrets.arr) }}
{{- end }}
{{- with $app.qualityProfile }}
- name: {{ $prefix }}_QUALITY_PROFILE
  value: {{ . | quote }}
{{- end }}
{{- end }}
- name: QBT_SERVER_DOMAINS
  value: {{ printf "qbittorrent;qbittorrent.%[1]s;qbittorrent.%[1]s.svc;qbittorrent.%[1]s.svc.cluster.local;qbittorrent.%[2]s" .Release.Namespace .Values.tailnet }}
- name: QBT_LISTEN_PORT
  value: {{ .Values.arr.qbittorrent.listenPort | quote }}
{{- end }}

{{- define "chart.service" -}}
apiVersion: v1
kind: Service
metadata:
  name: {{ .name }}
  labels:
    {{- include "chart.labels" . | nindent 4 }}
spec:
  ports:
    - port: {{ .port }}
      targetPort: http
      protocol: TCP
      name: http
  selector:
    {{- include "chart.labels" . | nindent 4 }}
{{- end }}

{{- define "chart.tailscaleIngress" -}}
{{- $host := printf "%s.%s" .name .root.Values.tailnet }}
apiVersion: networking.k8s.io/v1
kind: Ingress
metadata:
  name: {{ .name }}-tailscale-ingress
  labels:
    {{- include "chart.labels" . | nindent 4 }}
  annotations:
    tailscale.com/funnel: "false"
spec:
  ingressClassName: tailscale
  rules:
    - host: {{ $host }}
      http:
        paths:
          - path: /
            pathType: Prefix
            backend:
              service:
                name: {{ .name }}
                port:
                  name: http
  tls:
    - hosts:
        - {{ $host }}
{{- end }}

{{- define "chart.pvc" -}}
apiVersion: v1
kind: PersistentVolumeClaim
metadata:
  name: {{ .claim }}
  labels:
    {{- include "chart.labels" . | nindent 4 }}
  annotations:
    helm.sh/resource-policy: keep
spec:
  accessModes:
    - ReadWriteOnce
  storageClassName: {{ .storageClassName }}
  resources:
    requests:
      storage: {{ .size }}
{{- end }}
