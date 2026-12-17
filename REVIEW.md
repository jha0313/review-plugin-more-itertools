# 이 포크의 공개 비교에 쓰는 검토 기준

이 파일은 이번 포크 실험에서 고른 공개 원칙의 요약이에요. 업스트림의 새 규칙이나 실제 팀이 이 변경을 승인했다는 기록은 아니에요.

- 바뀌지 않은 API의 오류, 평가 순서, 입력 소비 방식은 지켜요. 반복할 수 없는 입력과 필요 이상으로 읽는 경우를 살펴봐요.
- 반복자는 가능하면 지연 평가해요. 유한한 입력이나 버퍼가 꼭 필요하다면 그 조건과 공간 사용량을 설명해요.
- 새 기능에는 테스트를 써요. 사용 예제가 문서의 약속과 일치하는지 확인해요. 설명용 구현과 문서가 보장한 동작을 구분해요.

근거는 이 포크의 [기준 커밋 AGENTS.md](https://github.com/jha0313/review-plugin-more-itertools/blob/a54fa18cd4c8be04382216eb026ec686fda69e3d/AGENTS.md)에서 Contribution requirements, Documentation philosophy, Iterator design principles 부분이에요.
