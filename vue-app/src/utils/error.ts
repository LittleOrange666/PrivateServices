import axios from "axios";

/** 取出要顯示給使用者的錯誤訊息；後端的 HTTPException 會把原因放在 detail。 */
export function errorMessage(e: unknown): string {
    if (axios.isAxiosError(e)) {
        const detail = e.response?.data?.detail;
        if (typeof detail === "string") return detail;
    }
    return (e as Error).message;
}
