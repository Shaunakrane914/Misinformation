variable "kubeconfig_path" {
  description = "Path to kubeconfig for target cluster (k3s / kind / EKS / GKE)."
  type        = string
  default     = "~/.kube/config"
}

variable "namespace" {
  description = "Kubernetes namespace for Project Aegis."
  type        = string
  default     = "aegis-protocol"
}

variable "container_image" {
  description = "Container image tag deployed to Kubernetes."
  type        = string
  default     = "ghcr.io/shaunakrane914/aegis-protocol:latest"
}

variable "min_replicas" {
  description = "Minimum replica count maintained by HorizontalPodAutoscaler."
  type        = number
  default     = 2
}

variable "max_replicas" {
  description = "Maximum replica count permitted during load bursts."
  type        = number
  default     = 6
}
