export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly detail: unknown,
  ) {
    super(`API error ${status}: ${typeof detail === "string" ? detail : JSON.stringify(detail)}`);
    this.name = "ApiError";
  }
}

/** openapi-fetch returns {data, error, response}; this turns an error into a throw. */
export function unwrap<T>(result: { data?: T; error?: unknown; response: Response }): T {
  if (result.error !== undefined || result.data === undefined) {
    const err = result.error as { detail?: unknown } | undefined;
    throw new ApiError(result.response.status, err?.detail ?? err ?? "no data");
  }
  return result.data;
}
