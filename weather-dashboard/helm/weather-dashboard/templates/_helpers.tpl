{{/*
Expand the name of the chart.
*/}}
{{- define "weather-dashboard.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/*
Create a default fully qualified app name.
*/}}
{{- define "weather-dashboard.fullname" -}}
{{- $name := default .Chart.Name .Values.nameOverride }}
{{- if .Values.fullnameOverride }}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- printf "%s-%s" .Release.Name $name | trunc 63 | trimSuffix "-" }}
{{- end }}
{{- end }}

{{- define "weather-dashboard.backend.fullname" -}}
{{- printf "%s-backend" (include "weather-dashboard.fullname" .) }}
{{- end }}

{{- define "weather-dashboard.frontend.fullname" -}}
{{- printf "%s-frontend" (include "weather-dashboard.fullname" .) }}
{{- end }}

{{/*
Chart label
*/}}
{{- define "weather-dashboard.chart" -}}
{{- printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/*
Common labels
*/}}
{{- define "weather-dashboard.labels" -}}
helm.sh/chart: {{ include "weather-dashboard.chart" . }}
app.kubernetes.io/name: {{ include "weather-dashboard.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end }}

{{/*
Backend selector labels
*/}}
{{- define "weather-dashboard.backend.selectorLabels" -}}
app.kubernetes.io/name: {{ include "weather-dashboard.name" . }}-backend
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{/*
Frontend selector labels
*/}}
{{- define "weather-dashboard.frontend.selectorLabels" -}}
app.kubernetes.io/name: {{ include "weather-dashboard.name" . }}-frontend
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{/*
ServiceAccount name
*/}}
{{- define "weather-dashboard.serviceAccountName" -}}
{{- if .Values.serviceAccount.create }}
{{- default (include "weather-dashboard.fullname" .) .Values.serviceAccount.name }}
{{- else }}
{{- default "default" .Values.serviceAccount.name }}
{{- end }}
{{- end }}
