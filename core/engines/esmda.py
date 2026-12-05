"""Ensemble smoother with multiple data assimilation for INSIM-FT.

The update follows the ES-MDA formulation used by Guo, Reynolds, and Zhao
(SPE-182660-PA).  Responses are whitened with the diagonal measurement-error
covariance and the gain is evaluated in ensemble space, so the expensive
linear solve scales with ensemble size instead of observation count.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class ParameterConstraints:
    """Bounds and the Eq. 31 pore-volume equality constraint."""

    lower: np.ndarray
    upper: np.ndarray
    pv_indices: np.ndarray
    total_pv: float

    @staticmethod
    def _project_bounded_sum(
        values: np.ndarray,
        lower: np.ndarray,
        upper: np.ndarray,
        target: float,
    ) -> np.ndarray:
        """Euclidean projection onto a box with one fixed-sum constraint."""
        minimum = float(np.sum(lower))
        maximum = float(np.sum(upper))
        if target < minimum - 1e-10 or target > maximum + 1e-10:
            raise ValueError(
                f"fixed pore volume {target:g} is outside feasible bounds [{minimum:g}, {maximum:g}]"
            )
        if np.isclose(target, minimum, rtol=0.0, atol=1e-12):
            return lower.copy()
        if np.isclose(target, maximum, rtol=0.0, atol=1e-12):
            return upper.copy()

        lambda_low = float(np.min(values - upper))
        lambda_high = float(np.max(values - lower))
        for _ in range(80):
            midpoint = 0.5 * (lambda_low + lambda_high)
            projected = np.clip(values - midpoint, lower, upper)
            if float(np.sum(projected)) > target:
                lambda_low = midpoint
            else:
                lambda_high = midpoint
        projected = np.clip(values - 0.5 * (lambda_low + lambda_high), lower, upper)
        residual = target - float(np.sum(projected))
        free = (projected > lower + 1e-10) & (projected < upper - 1e-10)
        if abs(residual) > 1e-9 and np.any(free):
            projected[free] += residual / int(np.count_nonzero(free))
        return np.clip(projected, lower, upper)

    def apply(self, ensemble: np.ndarray) -> np.ndarray:
        values = np.asarray(ensemble, dtype=float).copy()
        values = np.clip(values, self.lower[:, None], self.upper[:, None])
        if self.pv_indices.size:
            pv = values[self.pv_indices]
            lower = self.lower[self.pv_indices]
            upper = self.upper[self.pv_indices]
            for realization in range(pv.shape[1]):
                pv[:, realization] = self._project_bounded_sum(
                    pv[:, realization], lower, upper, self.total_pv
                )
            values[self.pv_indices] = pv
        return values


def equal_inflation_factors(assimilation_steps: int) -> np.ndarray:
    """Return alpha values satisfying sum(1 / alpha_k) = 1."""

    count = int(assimilation_steps)
    if count < 1:
        raise ValueError("assimilation_steps must be positive")
    return np.full(count, float(count), dtype=float)


def validate_inflation_factors(values) -> np.ndarray:
    alpha = np.asarray(values, dtype=float)
    if alpha.ndim != 1 or alpha.size == 0 or np.any(alpha <= 0.0):
        raise ValueError("inflation factors must be a non-empty positive vector")
    if not np.isclose(np.sum(1.0 / alpha), 1.0, rtol=1e-6, atol=1e-8):
        raise ValueError("inflation factors must satisfy sum(1 / alpha) = 1")
    return alpha


def esmda_update(
    ensemble: np.ndarray,
    responses: np.ndarray,
    observations: np.ndarray,
    sigma: np.ndarray,
    alpha: float,
    rng: np.random.Generator,
    constraints: ParameterConstraints | None = None,
    localization: np.ndarray | None = None,
    svd_rcond: float = 1e-10,
) -> np.ndarray:
    """Perform one stochastic ES-MDA update.

    Arrays use ``(quantity, realization)`` orientation.  The implementation
    uses the identity Y.T (Y Y.T + alpha I)^-1 =
    (Y.T Y + alpha I)^-1 Y.T after whitening by measurement uncertainty.
    """

    models = np.asarray(ensemble, dtype=float)
    data = np.asarray(responses, dtype=float)
    observed = np.asarray(observations, dtype=float).reshape(-1)
    std = np.asarray(sigma, dtype=float).reshape(-1)
    if models.ndim != 2 or data.ndim != 2:
        raise ValueError("ensemble and responses must be two-dimensional")
    if models.shape[1] != data.shape[1] or models.shape[1] < 2:
        raise ValueError("ensemble and response realization counts must match and exceed one")
    if data.shape[0] != observed.size or observed.size != std.size:
        raise ValueError("observation dimensions do not match responses")
    if np.any(~np.isfinite(data)) or np.any(~np.isfinite(models)):
        raise ValueError("ES-MDA inputs contain non-finite values")
    if np.any(std <= 0.0) or float(alpha) <= 0.0:
        raise ValueError("sigma and alpha must be positive")

    scale = np.sqrt(models.shape[1] - 1.0)
    model_anomaly = (models - np.mean(models, axis=1, keepdims=True)) / scale
    data_anomaly = (data - np.mean(data, axis=1, keepdims=True)) / scale
    whitened_anomaly = data_anomaly / std[:, None]

    perturbed = observed[:, None] + np.sqrt(alpha) * std[:, None] * rng.standard_normal(data.shape)
    whitened_innovation = (perturbed - data) / std[:, None]

    if localization is None:
        system = whitened_anomaly.T @ whitened_anomaly
        system.flat[:: system.shape[0] + 1] += float(alpha)
        eigenvalues, eigenvectors = np.linalg.eigh(system)
        cutoff = max(float(np.max(eigenvalues)) * float(svd_rcond), 1e-14)
        inverse = (
            eigenvectors * np.where(eigenvalues > cutoff, 1.0 / eigenvalues, 0.0)
        ) @ eigenvectors.T
        weights = inverse @ whitened_anomaly.T @ whitened_innovation
        updated = models + model_anomaly @ weights
    else:
        taper = np.asarray(localization, dtype=float)
        if taper.shape != (models.shape[0], data.shape[0]):
            raise ValueError(
                "localization must have shape (parameter_count, observation_count)"
            )
        if np.any(~np.isfinite(taper)) or np.any(taper < 0.0) or np.any(taper > 1.0):
            raise ValueError("localization weights must be finite and lie in [0, 1]")
        system = whitened_anomaly @ whitened_anomaly.T
        system.flat[:: system.shape[0] + 1] += float(alpha)
        eigenvalues, eigenvectors = np.linalg.eigh(system)
        cutoff = max(float(np.max(eigenvalues)) * float(svd_rcond), 1e-14)
        inverse = (
            eigenvectors * np.where(eigenvalues > cutoff, 1.0 / eigenvalues, 0.0)
        ) @ eigenvectors.T
        cross_covariance = model_anomaly @ whitened_anomaly.T
        localized_gain = (cross_covariance * taper) @ inverse
        updated = models + localized_gain @ whitened_innovation
    if constraints is not None:
        updated = constraints.apply(updated)
    return updated


def normalized_mismatch(responses: np.ndarray, observations: np.ndarray, sigma: np.ndarray) -> np.ndarray:
    """Eq. 32 normalized mismatch for every ensemble member."""

    response = np.asarray(responses, dtype=float)
    observed = np.asarray(observations, dtype=float).reshape(-1, 1)
    std = np.asarray(sigma, dtype=float).reshape(-1, 1)
    return np.mean(((response - observed) / std) ** 2, axis=0)
