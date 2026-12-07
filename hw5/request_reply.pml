mtype = { IDLE, WAITING, ACK, ERROR };
mtype phase = IDLE;
byte pending = 0;

active proctype Protocol() {
    do
    :: d_step {
        phase == IDLE ->
        pending++;
        phase = WAITING;
        printf("IDLE -> WAITING (pending=%d)\n", pending)
    }
    :: d_step {
        phase == WAITING ->
        phase = ACK;
        printf("WAITING -> ACK (pending=%d)\n", pending)
    }
    :: d_step {
        phase == ACK && pending == 1 ->
        pending--;
        phase = IDLE;
        printf("ACK -> IDLE (pending=%d)\n", pending)
    }
    :: d_step {
        phase == ACK && pending != 1 ->
        phase = ERROR;
        printf("ACK -> ERROR (pending=%d)\n", pending)
    }
    :: d_step {
        phase == ERROR ->
        printf("ERROR -> ERROR (pending=%d)\n", pending)
    }
#ifdef ALLOW_STALL
    :: d_step {
        phase == WAITING ->
        printf("WAITING -> WAITING (pending=%d)\n", pending)
    }
#endif
#ifdef SPURIOUS_ACK
    :: d_step {
        phase == IDLE ->
        phase = ACK;
        printf("IDLE -> ACK (pending=%d)\n", pending)
    }
#endif
    od
}

ltl no_error     { [] (phase != ERROR) }
ltl one_pending  { [] (pending <= 1) }
ltl valid_ack    { [] ((phase == ACK) -> (pending == 1)) }
ltl reply        { [] ((phase == WAITING) -> <> (phase == ACK)) }
ltl finish_ack   { [] ((phase == ACK) -> <> (phase == IDLE)) }
