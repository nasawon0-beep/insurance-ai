package com.insuranceai.android.ui

internal enum class ProfileReadStage { CONNECT, ENROLL, CHALLENGE, AUTHENTICATE, REVEAL }

internal fun profileReadError(status: Int, stage: ProfileReadStage): String = when (status) {
    403 -> if (stage == ProfileReadStage.ENROLL)
        "조회 권한 등록 코드가 만료되었거나 이미 사용되었습니다. PC에서 새 코드를 발급해 주세요."
        else "조회 인증이 만료되었거나 확인되지 않았습니다. 다시 인증해 주세요."
    401 -> "PC 연결 인증을 확인할 수 없습니다. 동기화 화면에서 연결을 확인해 주세요."
    404 -> "연결된 PC의 모아둠을 주민번호 조회 지원 버전으로 업데이트해 주세요."
    409 -> "PC에서 동기화가 중지되어 있습니다. PC의 설정·진단에서 연결 상태를 확인해 주세요."
    410 -> "PC에서 고객을 찾을 수 없습니다. 고객 목록을 동기화해 주세요."
    429 -> "조회 요청이 많습니다. 잠시 후 다시 시도해 주세요."
    else -> "PC와 같은 네트워크에 연결하고 모아둠이 실행 중인지 확인해 주세요."
}
