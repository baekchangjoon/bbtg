package com.example.stat;

import org.apache.ibatis.annotations.Insert;
import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Param;
import org.springframework.kafka.annotation.KafkaListener;
import org.springframework.stereotype.Component;

@Component
public class ShortColListener {
    public record ShortCol(String code) { }

    @Mapper
    public interface ShortMapper {
        @Insert("INSERT INTO SHORT_T (code) VALUES (#{code})")
        void insert(@Param("code") String code);
    }

    private final ShortMapper mapper;

    public ShortColListener(ShortMapper mapper) {
        this.mapper = mapper;
    }

    @KafkaListener(topics = "short-t", groupId = "g-short")
    public void onShort(ShortCol value) {
        mapper.insert(value.code());
    }
}
